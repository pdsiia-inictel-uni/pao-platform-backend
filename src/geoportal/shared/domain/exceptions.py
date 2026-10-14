"""Root of the domain exceptions.

Every exception carries a message CODE and its parameters instead of a sentence:
the interfaces layer translates it to the caller's language (i18n). It also lets
the interfaces layer map business failures to HTTP status codes without knowing
each concrete exception, and keeps the domain free from framework hierarchies.
"""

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
    """There is no published layer with that identifier.

    It does not tell «does not exist» apart from «exists but is not published»:
    revealing it would allow enumerating the private catalog from an API without
    authentication.
    """

    def __init__(self, slug: str) -> None:
        super().__init__("layer.not-found", slug=slug)


class Conflict(DomainError):
    """HTTP 409: the resource exists but is not in the state the operation needs."""


class RejectedInput(DomainError):
    """HTTP 422: the user's file is not usable. The message is delivered as is,
    because it describes their file —never the infrastructure— and without it
    they would not know what to fix."""


class InvalidRequest(DomainError):
    """HTTP 400 with a readable message for whoever misuses the API."""


class QuotaExceeded(DomainError):
    """HTTP 429."""
