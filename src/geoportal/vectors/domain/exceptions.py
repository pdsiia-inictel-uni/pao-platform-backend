"""Exceptions of the vector layers context."""

from __future__ import annotations

from geoportal.shared.domain.exceptions import (
    Conflict,
    QuotaExceeded,
    RejectedInput,
    ResourceNotFound,
)


class VectorRejected(RejectedInput):
    """The uploaded KML is not usable. Its message reaches the user as is."""


class VectorQuotaExceeded(QuotaExceeded):
    def __init__(self, maximum: int) -> None:
        super().__init__("kml.quota-exceeded", maximum=maximum)


class VectorLayerAlreadyUploaded(Conflict):
    """A project has a single KML layer."""

    def __init__(self) -> None:
        super().__init__("kml.already-uploaded")


class VectorLayerNotFound(ResourceNotFound):
    """It does not tell «does not exist» apart from «belongs to another project»."""

    def __init__(self, slug: str) -> None:
        super().__init__("vector.not-found", slug=slug)
