"""Ports of the reports context."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from geoportal.reports.domain.model.flight_report import FlightReport
from geoportal.reports.domain.model.value_objects import FlightReference


class ReportReader(Protocol):
    def read(self, content: bytes) -> FlightReport:
        """Raises `ReportRejected` if the file is not a valid report."""


@dataclass(frozen=True)
class RegisteredReport:
    id: int
    external_id: UUID
    flight_id: int


class ReportRepository(Protocol):
    def register(self, project_id: int, report: FlightReport, filename: str,
                 replaces: Sequence[int] = ()) -> RegisteredReport:
        """Saves the flight and everything read from its report, all or nothing.

        `replaces`: flights whose failed report gives way to this one.
        Raises `ReportAlreadyUploaded` if the project already has one."""

    def index_status(self, flight_id: int) -> str | None:
        """`None` if the flight has no report."""

    def flights(self, project_id: int) -> list[dict[str, Any]]: ...

    def palms(self, flight_id: int) -> dict[str, int]:
        """Palms by species key; empty if the report did not count them."""

    def geojson(self, flight_id: int) -> dict[str, Any]: ...

    def bounding_box(self, flight_id: int) -> dict[str, float] | None: ...


class ProjectFlights(Protocol):
    def by_id(self, project_id: int, flight_id: int) -> FlightReference | None: ...

    def delete(self, project_id: int, flight_id: int) -> bool:
        """With its report, index and chat (cascade)."""


class BackgroundTasks(Protocol):
    def submit(self, function, *arguments) -> None:
        """Runs without blocking the response."""


class ReportIndexing(Protocol):
    def __call__(self, report_id: int, flight_id: int, project_id: int) -> None:
        """Builds the semantic index of a registered report."""
