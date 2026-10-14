"""Flights of the project and their linked layers (SQL)."""

from __future__ import annotations

from datetime import date

from geoportal.reports.application.outbound_services import ProjectEnvelope, ProjectLayer
from geoportal.reports.domain.model.value_objects import FlightReference, PublishedRaster
from geoportal.shared.domain.value_objects import Extent
from geoportal.shared.infrastructure.database import Connections


def _flight(r: dict | None) -> FlightReference | None:
    return FlightReference(r["id"], r["code"], r["captured_on"]) if r else None


class SqlProjectFlights:
    """Implements `ProjectFlights`."""

    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def by_id(self, project_id: int, flight_id: int) -> FlightReference | None:
        with self._connection() as conn:
            return _flight(conn.execute(
                "SELECT id, code, captured_on FROM flights WHERE id = %s AND project_id = %s",
                (flight_id, project_id)).fetchone())

    def by_code(self, project_id: int, code: str) -> FlightReference | None:
        with self._connection() as conn:
            return _flight(conn.execute(
                "SELECT id, code, captured_on FROM flights WHERE project_id = %s AND code = %s",
                (project_id, code)).fetchone())

    def find_or_create(self, project_id: int, code: str, zone: str | None,
                       version: str | None, captured_on: date | None,
                       source_folder: str | None) -> tuple[FlightReference, bool]:
        with self._connection() as conn:
            created = conn.execute(
                """
                INSERT INTO flights (project_id, code, zone, version, captured_on, source_folder)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (project_id, code) DO NOTHING
                RETURNING id
                """,
                (project_id, code, zone, version, captured_on,
                 (source_folder or "")[:255] or None)).fetchone() is not None
        flight = self.by_code(project_id, code)
        if flight is None:
            raise RuntimeError(f"flight {code} could not be created")
        return flight, created

    def count(self, project_id: int) -> int:
        with self._connection() as conn:
            return conn.execute("SELECT count(*) AS n FROM flights WHERE project_id = %s",
                                (project_id,)).fetchone()["n"]

    def single(self, project_id: int) -> FlightReference | None:
        with self._connection() as conn:
            rows = conn.execute("SELECT id, code, captured_on FROM flights "
                                "WHERE project_id = %s LIMIT 2", (project_id,)).fetchall()
        return _flight(rows[0]) if len(rows) == 1 else None


class SqlProjectRasters:
    """Implements `ProjectRasters`."""

    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def rasters_of(self, flight_id: int) -> list[PublishedRaster]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT slug, title, ST_XMin(extent_4326) AS a, ST_YMin(extent_4326) AS b,
                       ST_XMax(extent_4326) AS c, ST_YMax(extent_4326) AS d
                  FROM uploads WHERE flight_id = %s ORDER BY created_at
                """, (flight_id,)).fetchall()
        return [PublishedRaster(r["slug"], r["title"],
                                Extent.in_wgs84(r["a"], r["b"], r["c"], r["d"])) for r in rows]

    def layers_of_project(self, project_id: int) -> list[ProjectLayer]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT u.slug, u.title, u.workspace || ':' || u.layer_name AS wms, u.native_srid,
                       ST_XMin(u.extent_4326) AS a, ST_YMin(u.extent_4326) AS b,
                       ST_XMax(u.extent_4326) AS c, ST_YMax(u.extent_4326) AS d,
                       u.gsd_cm, f.id AS flight_id, f.code, f.captured_on,
                       u.product_type, u.data_type,
                       (SELECT count(*) FROM upload_bands b WHERE b.upload_id = u.id) AS bands
                  FROM uploads u LEFT JOIN flights f ON f.id = u.flight_id
                 WHERE u.project_id = %s
                 ORDER BY f.captured_on DESC NULLS LAST, u.created_at DESC
                """, (project_id,)).fetchall()
        return [ProjectLayer(r["slug"], r["title"], r["wms"], r["native_srid"], r["a"], r["b"],
                             r["c"], r["d"], r["gsd_cm"], r["flight_id"], r["code"],
                             r["captured_on"], r["product_type"], r["data_type"], r["bands"])
                for r in rows]

    def link(self, slug: str, flight_id: int, project_id: int) -> bool:
        with self._connection() as conn:
            return conn.execute(
                """
                UPDATE uploads u SET flight_id = f.id
                  FROM flights f
                 WHERE f.id = %s AND f.project_id = %s AND u.slug = %s
                   AND u.project_id = f.project_id
                """, (flight_id, project_id, slug)).rowcount > 0

    def envelope_of_project(self, project_id: int) -> ProjectEnvelope | None:
        with self._connection() as conn:
            r = conn.execute(
                """
                SELECT ST_XMin(g) AS a, ST_YMin(g) AS b, ST_XMax(g) AS c, ST_YMax(g) AS d,
                       ST_X(ST_Centroid(g)) AS cx, ST_Y(ST_Centroid(g)) AS cy,
                       ST_Area(g::geography) / 10000.0 AS ha
                  FROM (SELECT ST_Union(extent_4326) AS g FROM uploads WHERE project_id = %s) s
                 WHERE g IS NOT NULL
                """, (project_id,)).fetchone()
        if r is None:
            return None
        return ProjectEnvelope(r["a"], r["b"], r["c"], r["d"], r["cx"], r["cy"], float(r["ha"]))
