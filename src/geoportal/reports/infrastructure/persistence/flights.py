"""Flights of the project (SQL)."""

from __future__ import annotations

from geoportal.reports.domain.model.value_objects import FlightReference
from geoportal.shared.infrastructure.database import Connections


class SqlProjectFlights:
    """Implements `ProjectFlights`."""

    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def by_id(self, project_id: int, flight_id: int) -> FlightReference | None:
        with self._connection() as conn:
            r = conn.execute("SELECT id, code FROM flights WHERE id = %s AND project_id = %s",
                             (flight_id, project_id)).fetchone()
        return FlightReference(r["id"], r["code"]) if r else None

    def delete(self, project_id: int, flight_id: int) -> bool:
        with self._connection() as conn:
            return conn.execute("DELETE FROM flights WHERE id = %s AND project_id = %s",
                                (flight_id, project_id)).rowcount > 0
