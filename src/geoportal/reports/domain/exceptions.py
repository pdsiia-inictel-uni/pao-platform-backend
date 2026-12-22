"""Exceptions of the reports context."""

from __future__ import annotations

from geoportal.shared.domain.exceptions import Conflict, InvalidRequest, ResourceNotFound


class ReportRejected(InvalidRequest):
    """The PDF is not accepted (not a PDF, empty, too large, unknown template)."""


class ReportAlreadyUploaded(Conflict):
    """A project has a single PDF report."""

    def __init__(self) -> None:
        super().__init__("report.already-uploaded")


class FlightNotFound(ResourceNotFound):
    ...


class PreviewNotFound(ResourceNotFound):
    def __init__(self) -> None:
        super().__init__("preview.not-found")


class ChatUnavailable(Conflict):
    """The flight exists but its report is not ready to chat. The message says what is missing."""
