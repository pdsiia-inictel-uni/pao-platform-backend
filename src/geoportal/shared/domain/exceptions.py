"""Root of the domain exceptions."""

from __future__ import annotations

from typing import Any


class DomainError(Exception):
    def __init__(self, code: str, **params: Any) -> None:
        super().__init__(code if not params else f"{code} {params}")
        self.code = code
        self.params = params


class InvalidDomainValue(DomainError):
    """A value does not satisfy the invariants of its Value Object. HTTP 400."""


class InvalidCoordinate(InvalidDomainValue):
    """A Coordinate cannot be represented in its Reference System."""


class ResourceNotFound(DomainError):
    """HTTP 404. The message never tells «does not exist» apart from «is not yours»."""


class LayerNotFound(ResourceNotFound):
    """There is no published layer with that identifier."""

    def __init__(self, slug: str) -> None:
        super().__init__("layer.not-found", slug=slug)


class Conflict(DomainError):
    """HTTP 409: the resource exists but is not in the state the operation needs."""


class RejectedInput(DomainError):
    """HTTP 422: the user's file is not usable."""


class InvalidRequest(DomainError):
    """HTTP 400 with a readable message for whoever misuses the API."""


class QuotaExceeded(DomainError):
    """HTTP 429."""


class Unauthenticated(DomainError):
    """HTTP 401: the operation needs a signed-in publisher or administrator."""


class Forbidden(DomainError):
    """HTTP 403: the user is known but this operation is not theirs to do."""
