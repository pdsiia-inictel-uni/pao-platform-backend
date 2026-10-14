"""PDF extraction (deterministic parser) and persistence in the `rag` schema.

Every write of a report happens in ONE transaction. A half report —facts yes,
detail table no— would be worse than none: the cross validations would match by
chance and the chat would answer with full confidence about 60 images out of 200.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from psycopg import Connection

from geoportal.reports.application.outbound_services import Inspection
from geoportal.reports.domain.services import chat_unavailable_reason
from geoportal.reports.infrastructure.parser import (
    ErrorCode,
    ImageStatus,
    ParsedReport,
    ReportWarning,
    WarningCode,
    parse,
)
from geoportal.shared.domain.messages import Message
from geoportal.shared.infrastructure.database import Connections

log = logging.getLogger(__name__)

_IMAGE_SQL = """
INSERT INTO rag.image_results
    (report_id, flight_id, project_id, image_index, filename, is_selected, status,
     coverage_pct, area_m2, tree_count, geom)
VALUES
    (%(report_id)s, %(flight_id)s, %(project_id)s, %(image_index)s, %(filename)s,
     %(is_selected)s, %(status)s, %(coverage_pct)s, %(area_m2)s, %(tree_count)s,
     CASE WHEN %(lon)s::double precision IS NULL THEN NULL
          ELSE ST_SetSRID(ST_MakePoint(%(lon)s::double precision, %(lat)s::double precision), 4326)
     END)
"""


def _number(v: Decimal | None) -> float | None:
    return None if v is None else float(v)


def facts_resource(report: ParsedReport) -> list[dict[str, Any]]:
    return [{"key": f.fact_key, "value": f.fact_value, "numericValue": f.numeric_value,
             "unit": f.unit, "readable": f.confidence > 0, "rawText": f.raw_source_text}
            for f in report.summary_facts]


class PdfReportExtractor:
    """Implements `ReportExtractor`."""

    def __init__(self, connection: Connections, relative: Callable[[Path], str]) -> None:
        self._connection = connection
        # The database stores the path RELATIVE to the reports directory.
        self._relative = relative

    # --- reading without persisting ---------------------------------------------------
    def inspect(self, path: Path) -> Inspection:
        report = parse(path)
        if report.status != "READY" or report.flight is None:
            return Inspection(ok=False, error_code=report.error_code or ErrorCode.NO_FLIGHT,
                              error_message=report.error_message
                              or "the PDF does not declare a readable flight",
                              page_count=report.page_count)
        f = report.flight
        statuses = [i.status for i in report.image_results]
        return Inspection(
            ok=True, flight_code=f.flight_code, zone=f.zone, version=f.version,
            capture_date=f.capture_date, source_folder=f.source_folder,
            template_version=report.template_version, generated_at=report.generated_at,
            page_count=report.page_count, image_count=len(report.image_results),
            images_ok=statuses.count(ImageStatus.OK),
            images_failed=statuses.count(ImageStatus.FAILED),
            images_pending=statuses.count(ImageStatus.PENDING),
            facts=json.loads(json.dumps(facts_resource(report), default=str)),
            assets={a.asset_type: a.filename for a in report.assets},
            warnings=json.loads(json.dumps([w.as_dict() for w in report.warnings], default=str)),
        )

    # --- ingestion --------------------------------------------------------------------
    def register_pending(self, *, external_id: UUID, flight_id: int, project_id: int,
                         path: Path, filename: str) -> int:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with self._connection() as conn:
            conn.execute("DELETE FROM rag.reports WHERE flight_id = %s", (flight_id,))
            row = conn.execute(
                """
                INSERT INTO rag.reports (external_id, flight_id, project_id, file_path, filename,
                                         content_hash, status, index_status)
                VALUES (%s, %s, %s, %s, %s, %s, 'PENDING', 'PENDING')
                RETURNING id
                """,
                (external_id, flight_id, project_id, self._relative(path), filename,
                 digest)).fetchone()
        return row["id"]

    def process(self, report_id: int, flight_id: int, project_id: int, path: Path) -> bool:
        try:
            with self._connection() as conn:
                conn.execute("UPDATE rag.reports SET status = 'PROCESSING' WHERE id = %s",
                             (report_id,))
            report = parse(path)
            extra = self._check_against_flight(report, flight_id)
            with self._connection() as conn:
                self._save(conn, report_id, flight_id, project_id, report, extra)
            log.info("Report %s -> %s (%d images, %d warnings)", report_id, report.status,
                     len(report.image_results), len(report.warnings) + len(extra))
            return report.status == "READY"
        except Exception as exc:  # noqa: BLE001 — in the background there is no one to propagate to
            log.exception("Processing report %s failed", report_id)
            try:
                with self._connection() as conn:
                    conn.execute(
                        "UPDATE rag.reports SET status = 'FAILED', error_code = %s, "
                        "error_message = %s, index_status = NULL, processed_at = %s WHERE id = %s",
                        (ErrorCode.INTERNAL_ERROR, f"{type(exc).__name__}: {exc}"[:2000],
                         datetime.now(timezone.utc), report_id))
            except Exception:  # noqa: BLE001
                log.exception("Besides, the failure of report %s could not be recorded", report_id)
            return False

    def _check_against_flight(self, report: ParsedReport, flight_id: int) -> list[ReportWarning]:
        """Detects the most expensive mistake: uploading the report of the wrong flight."""
        if report.status != "READY" or report.flight is None:
            return []
        with self._connection() as conn:
            flight = conn.execute("SELECT code, captured_on FROM flights WHERE id = %s",
                                  (flight_id,)).fetchone()
        if flight is None:
            return []
        warnings: list[ReportWarning] = []
        if report.flight.flight_code and report.flight.flight_code != flight["code"]:
            warnings.append(ReportWarning(
                WarningCode.COUNT_MISMATCH,
                Message.of("report.warning.other-flight", pdf_flight=report.flight.flight_code,
                           flight=flight["code"]),
                {"pdf_flight_code": report.flight.flight_code, "declared_flight_code": flight["code"]}))
        if (report.flight.capture_date and flight["captured_on"]
                and report.flight.capture_date != flight["captured_on"]):
            warnings.append(ReportWarning(
                WarningCode.DATE_MISMATCH,
                Message.of("report.warning.other-date", pdf_date=str(report.flight.capture_date),
                           flight_date=str(flight["captured_on"])),
                {"pdf_date": str(report.flight.capture_date),
                 "declared_date": str(flight["captured_on"])}))
        return warnings

    @staticmethod
    def _save(conn: Connection, report_id: int, flight_id: int, project_id: int,
              report: ParsedReport, extra: list[ReportWarning]) -> None:
        for table in ("summary_facts", "image_results", "report_assets", "fragments"):
            conn.execute(f"DELETE FROM rag.{table} WHERE report_id = %s", (report_id,))
        warnings = [w.as_dict() for w in report.warnings + extra]
        ready = report.status == "READY"
        conn.execute(
            """
            UPDATE rag.reports
               SET status = %s, error_code = %s, error_message = %s, template_version = %s,
                   generated_at = %s, page_count = %s, raw_text = %s, warnings = %s::jsonb,
                   processed_at = %s, index_status = %s
             WHERE id = %s
            """,
            (report.status, report.error_code, report.error_message, report.template_version,
             report.generated_at, report.page_count, report.raw_text or None,
             json.dumps(warnings, ensure_ascii=False, default=str),
             datetime.now(timezone.utc), "PENDING" if ready else None, report_id))
        if not ready:
            # Unknown template or unreadable PDF: not a single data row.
            return
        cur = conn.cursor()
        cur.executemany(
            """
            INSERT INTO rag.summary_facts (report_id, flight_id, project_id, fact_key, fact_value,
                                           numeric_value, unit, confidence, raw_source_text)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            [(report_id, flight_id, project_id, f.fact_key, f.fact_value, f.numeric_value, f.unit,
              f.confidence, f.raw_source_text) for f in report.summary_facts])
        cur.executemany(_IMAGE_SQL, [
            {"report_id": report_id, "flight_id": flight_id, "project_id": project_id,
             "image_index": i.image_index, "filename": i.filename, "is_selected": i.is_selected,
             "status": i.status, "coverage_pct": i.coverage_pct, "area_m2": i.area_m2,
             "tree_count": i.tree_count, "lat": i.lat, "lon": i.lon}
            for i in report.image_results])
        if report.assets:
            cur.executemany(
                "INSERT INTO rag.report_assets (report_id, asset_type, filename) VALUES (%s, %s, %s)",
                [(report_id, a.asset_type, a.filename) for a in report.assets])

    def delete_report(self, flight_id: int) -> tuple[UUID, str] | None:
        with self._connection() as conn:
            row = conn.execute("DELETE FROM rag.reports WHERE flight_id = %s "
                               "RETURNING external_id, file_path", (flight_id,)).fetchone()
        return (row["external_id"], row["file_path"]) if row else None

    # --- queries ------------------------------------------------------------------------
    def status(self, flight_id: int) -> dict[str, Any] | None:
        with self._connection() as conn:
            return conn.execute(
                """
                SELECT r.external_id AS "reportId", r.status, r.error_code AS "errorCode",
                       r.error_message AS "errorMessage", r.warnings,
                       r.processed_at AS "processedAt", r.uploaded_at AS "uploadedAt",
                       r.template_version AS "templateVersion", r.filename,
                       r.page_count AS "pageCount", r.generated_at AS "generatedAt",
                       r.index_status AS "indexStatus", r.index_error AS "indexError",
                       r.indexed_at AS "indexedAt", r.fragment_count AS "fragmentCount"
                  FROM rag.reports r WHERE r.flight_id = %s
                """, (flight_id,)).fetchone()

    def ready_report(self, flight_id: int) -> dict[str, Any] | None:
        with self._connection() as conn:
            return conn.execute(
                "SELECT id, external_id, project_id, file_path, page_count, index_status "
                "FROM rag.reports WHERE flight_id = %s AND status = 'READY'",
                (flight_id,)).fetchone()

    def flights(self, project_id: int) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT f.id AS "flightId", f.code AS "flightCode", f.zone,
                       f.version, f.captured_on AS "capturedOn", r.status AS "reportStatus",
                       r.external_id AS "reportId", r.processed_at AS "processedAt",
                       r.index_status AS "indexStatus", r.page_count AS "pageCount"
                  FROM flights f
                  LEFT JOIN rag.reports r ON r.flight_id = f.id
                 WHERE f.project_id = %s
                 ORDER BY f.captured_on DESC NULLS LAST, f.code
                """, (project_id,)).fetchall()
        for r in rows:
            r["chatAvailable"] = (r["reportStatus"] is not None and chat_unavailable_reason(
                r["reportStatus"], r["indexStatus"]) is None)
        return rows

    def geojson(self, flight_id: int) -> dict[str, Any]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT i.image_index, i.filename, i.status, i.is_selected, i.coverage_pct,
                       i.area_m2, i.tree_count, ST_AsGeoJSON(i.geom)::json AS geometry
                  FROM rag.image_results i
                 WHERE i.flight_id = %s AND i.geom IS NOT NULL
                 ORDER BY i.image_index
                """, (flight_id,)).fetchall()
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": r["image_index"], "geometry": r["geometry"],
             "properties": {"image_index": r["image_index"], "filename": r["filename"],
                            "status": r["status"], "is_selected": r["is_selected"],
                            "coverage_pct": _number(r["coverage_pct"]),
                            "area_m2": _number(r["area_m2"]), "tree_count": r["tree_count"]}}
            for r in rows]}

    def facts(self, flight_id: int) -> list[dict[str, Any]]:
        with self._connection() as conn:
            return conn.execute(
                """
                SELECT fact_key AS "factKey", fact_value AS "factValue",
                       numeric_value AS "numericValue", unit, confidence,
                       raw_source_text AS "rawSourceText"
                  FROM rag.summary_facts WHERE flight_id = %s ORDER BY id
                """, (flight_id,)).fetchall()

    def assets(self, flight_id: int) -> dict[str, str]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT a.asset_type, a.filename FROM rag.report_assets a "
                "JOIN rag.reports r ON r.id = a.report_id WHERE r.flight_id = %s "
                "ORDER BY a.asset_type", (flight_id,)).fetchall()
        return {r["asset_type"]: r["filename"] for r in rows}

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
