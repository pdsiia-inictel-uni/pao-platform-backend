"""Exceptions of the reports context."""

from __future__ import annotations

from geoportal.shared.domain.exceptions import Conflict, InvalidRequest, ResourceNotFound


class ReportRejected(InvalidRequest):
    """The file is not a flight report the geoportal can read. The message says why."""


class ReportAlreadyUploaded(Conflict):
    """A project has a single report."""

    def __init__(self) -> None:
        super().__init__("report.already-uploaded")


class FlightNotFound(ResourceNotFound):
    ...


class ChatUnavailable(Conflict):
    """The flight exists but its report is not ready to chat. The message says what is missing."""
