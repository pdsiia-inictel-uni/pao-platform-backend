"""Exceptions of the reports context."""

from __future__ import annotations

from geoportal.shared.domain.exceptions import Conflict, InvalidRequest, ResourceNotFound


class ReportRejected(InvalidRequest):
    """The PDF is not accepted (not a PDF, empty, too large, unknown template).
    The message is useful for whoever uploads the file: it is delivered as is."""


class FlightNotFound(ResourceNotFound):
    """404 and never 403, even when the cause is that the flight belongs to
    another project: a 403 would confirm it exists and allow enumerating other
    people's flights."""


class PreviewNotFound(ResourceNotFound):
    def __init__(self) -> None:
        super().__init__("preview.not-found")


class ChatUnavailable(Conflict):
    """The flight exists but its report is not ready to chat. The message says what is missing."""
