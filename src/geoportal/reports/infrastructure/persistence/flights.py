"""Flights of the project (SQL)."""

from __future__ import annotations

from datetime import date

from geoportal.reports.domain.model.value_objects import FlightReference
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

    def delete(self, project_id: int, flight_id: int) -> bool:
        with self._connection() as conn:
            return conn.execute("DELETE FROM flights WHERE id = %s AND project_id = %s",
                                (flight_id, project_id)).rowcount > 0
