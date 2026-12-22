"""Flight reports in the `rag` schema (SQL)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any
from uuid import uuid4

from psycopg import errors

from geoportal.reports.application.outbound_services import RegisteredReport
from geoportal.reports.domain.exceptions import ReportAlreadyUploaded
from geoportal.reports.domain.model.flight_report import FlightReport
from geoportal.reports.domain.model.value_objects import PALM_SPECIES
from geoportal.reports.domain.services import chat_unavailable_reason
from geoportal.shared.infrastructure.database import Connections


class SqlReportRepository:
    """Implements `ReportRepository`."""

    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def register(self, project_id: int, report: FlightReport, filename: str,
                 replaces: Sequence[int] = ()) -> RegisteredReport:
        external_id = uuid4()
        try:
            # One transaction: if the new one is not saved, the failed one stays.
            with self._connection() as conn:
                conn.execute(
                    "DELETE FROM flights f USING rag.reports r WHERE r.flight_id = f.id "
                    "AND f.id = ANY(%s) AND f.project_id = %s "
                    "AND r.index_status = 'FAILED'",
                    (list(replaces), project_id))
                flight_id = conn.execute(
                    """
                    INSERT INTO flights (project_id, code, zone, version, captured_on, source_folder)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (project_id, code) DO UPDATE
                       SET zone = EXCLUDED.zone, version = EXCLUDED.version,
                           captured_on = EXCLUDED.captured_on, source_folder = EXCLUDED.source_folder
                    RETURNING id
                    """, (project_id, report.flight_code, report.zone, report.version,
                          report.captured_on, report.source_folder)).fetchone()["id"]
                report_id = conn.execute(
                    """
                    INSERT INTO rag.reports (external_id, flight_id, project_id, filename,
                                             content_hash, template_version, generated_at, raw_text,
                                             index_status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'PENDING')
                    RETURNING id
                    """, (external_id, flight_id, project_id, filename,
                          hashlib.sha256(report.source_text.encode()).hexdigest(),
                          report.format_version, report.generated_at, report.source_text)
                ).fetchone()["id"]
                cur = conn.cursor()
                cur.executemany(
                    "INSERT INTO rag.summary_facts (report_id, flight_id, project_id, fact_key, "
                    "fact_value, numeric_value, unit) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    [(report_id, flight_id, project_id, f.key, f.value, f.number, f.unit)
                     for f in report.facts])
                cur.executemany(
                    "INSERT INTO rag.image_results (report_id, flight_id, project_id, image_index, "
                    "filename, tree_count, geom) VALUES (%s, %s, %s, %s, %s, %s, "
                    "ST_SetSRID(ST_MakePoint(%s, %s), 4326))",
                    [(report_id, flight_id, project_id, p.index, p.filename, p.palms, p.lon, p.lat)
                     for p in report.photos])
        except errors.UniqueViolation as exc:
            raise ReportAlreadyUploaded() from exc
        return RegisteredReport(report_id, external_id, flight_id)

    # --- queries ------------------------------------------------------------------------
    def status(self, flight_id: int) -> dict[str, Any] | None:
        with self._connection() as conn:
            return conn.execute(
                """
                SELECT external_id AS "reportId",
                       uploaded_at AS "uploadedAt", template_version AS "templateVersion",
                       filename, generated_at AS "generatedAt", index_status AS "indexStatus",
                       indexed_at AS "indexedAt", fragment_count AS "fragmentCount"
                  FROM rag.reports WHERE flight_id = %s
                """, (flight_id,)).fetchone()

    def flights(self, project_id: int) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT f.id AS "flightId", f.code AS "flightCode", f.zone,
                       f.version, f.captured_on AS "capturedOn",
                       r.external_id AS "reportId", r.filename,
                       r.index_status AS "indexStatus",
                       (SELECT count(*) FROM rag.image_results i
                         WHERE i.report_id = r.id) AS photos,
                       (SELECT s.numeric_value::int FROM rag.summary_facts s
                         WHERE s.report_id = r.id AND s.fact_key = 'palms_total') AS palms
                  FROM flights f
                  LEFT JOIN rag.reports r ON r.flight_id = f.id
                 WHERE f.project_id = %s
                 ORDER BY f.captured_on DESC NULLS LAST, f.code
                """, (project_id,)).fetchall()
        for r in rows:
            r["chatAvailable"] = chat_unavailable_reason(
                r["indexStatus"], has_report=r["reportId"] is not None) is None
        return rows

    def palms(self, flight_id: int) -> dict[str, int]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT fact_key, numeric_value FROM rag.summary_facts "
                "WHERE flight_id = %s AND fact_key = ANY(%s)",
                (flight_id, [f"palms_{key}" for key in PALM_SPECIES])).fetchall()
        return {r["fact_key"].removeprefix("palms_"): int(r["numeric_value"]) for r in rows}

    def geojson(self, flight_id: int) -> dict[str, Any]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT image_index, filename, tree_count, ST_AsGeoJSON(geom)::json AS geometry
                  FROM rag.image_results
                 WHERE flight_id = %s AND geom IS NOT NULL
                 ORDER BY image_index
                """, (flight_id,)).fetchall()
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": r["image_index"], "geometry": r["geometry"],
             "properties": {"image_index": r["image_index"], "filename": r["filename"],
                            "palms": r["tree_count"]}}
            for r in rows]}

    def bounding_box(self, flight_id: int) -> dict[str, float] | None:
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT ST_XMin(e) AS "minLon", ST_YMin(e) AS "minLat",
                       ST_XMax(e) AS "maxLon", ST_YMax(e) AS "maxLat"
                  FROM (SELECT ST_Extent(geom)::geometry AS e FROM rag.image_results
                         WHERE flight_id = %s AND geom IS NOT NULL) s
                """, (flight_id,)).fetchone()
        if row is None or row["minLon"] is None:
            return None
        return {k: float(v) for k, v in row.items()}
