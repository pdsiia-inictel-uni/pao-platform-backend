"""Exceptions of the uploads context."""

from __future__ import annotations

from geoportal.shared.domain.exceptions import QuotaExceeded, RejectedInput


class UploadRejected(RejectedInput):
    """The uploaded file is not usable. Its message reaches the user as is."""


class UploadQuotaExceeded(QuotaExceeded):
    def __init__(self, maximum: int) -> None:
        super().__init__("upload.quota-exceeded", maximum=maximum)
