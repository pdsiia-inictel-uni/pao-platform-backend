"""Value Objects shared by several bounded contexts."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .exceptions import InvalidDomainValue

# Format of every public identity (layers, uploads, projects).
SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$"
_SLUG = re.compile(SLUG_PATTERN)


@dataclass(frozen=True)
class Extent:
    """Rectangular envelope in degrees (WGS84)."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float

    def __post_init__(self) -> None:
        if self.min_x >= self.max_x or self.min_y >= self.max_y:
            raise InvalidDomainValue("extent.degenerate", min_x=self.min_x, min_y=self.min_y,
                                     max_x=self.max_x, max_y=self.max_y)


@dataclass(frozen=True)
class LayerSlug:
    """Public identity of a layer: the only thing the client can name."""

    value: str

    def __post_init__(self) -> None:
        if not self.value or not self.value.strip():
            raise InvalidDomainValue("layer.slug-required")
        if not _SLUG.match(self.value):
            raise InvalidDomainValue("layer.slug-invalid")

    def __str__(self) -> str:
        return self.value
