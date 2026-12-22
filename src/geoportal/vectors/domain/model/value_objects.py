"""Value Objects of the vector layers (KML with points, lines and polygons)."""

from __future__ import annotations

import codecs
import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from geoportal.shared.domain.exceptions import InvalidDomainValue


class GeometryFamily(Enum):
    """What a feature draws. A collection can belong to several families."""

    POINT = "POINT"
    LINE = "LINE"
    POLYGON = "POLYGON"


@dataclass(frozen=True)
class VectorLimits:
    """Caps of a vector upload."""

    max_size_bytes: int
    max_features: int
    max_vertices: int
    max_uploads_per_source: int
    #: Nesting of Folder/Document/MultiGeometry. Real files stay under 10.
    max_depth: int = 64
    #: Attributes kept per feature (`<ExtendedData>`).
    max_attributes: int = 50

    def __post_init__(self) -> None:
        for name in ("max_size_bytes", "max_features", "max_vertices", "max_uploads_per_source",
                     "max_depth", "max_attributes"):
            if getattr(self, name) <= 0:
                raise InvalidDomainValue("vector-limits.not-positive", name=name)

    @property
    def max_size_mb(self) -> int:
        return max(1, self.max_size_bytes // (1024 * 1024))


@dataclass(frozen=True)
class Bounds:
    """WGS84 envelope of the features."""

    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float

    def __post_init__(self) -> None:
        values = (self.min_lon, self.min_lat, self.max_lon, self.max_lat)
        if not all(math.isfinite(v) for v in values):
            raise InvalidDomainValue("vector.bounds-invalid")
        if not (-180 <= self.min_lon <= self.max_lon <= 180
                and -90 <= self.min_lat <= self.max_lat <= 90):
            raise InvalidDomainValue("vector.bounds-invalid")

    def union(self, other: Bounds) -> Bounds:
        return Bounds(min(self.min_lon, other.min_lon), min(self.min_lat, other.min_lat),
                      max(self.max_lon, other.max_lon), max(self.max_lat, other.max_lat))

    def intersects(self, min_lon: float, max_lon: float, min_lat: float, max_lat: float) -> bool:
        return (self.max_lon >= min_lon and self.min_lon <= max_lon
                and self.max_lat >= min_lat and self.min_lat <= max_lat)


@dataclass(frozen=True)
class VectorFeature:
    """A placemark of the KML, already validated."""

    geometry: Mapping[str, Any]
    families: frozenset[GeometryFamily]
    name: str | None = None
    description: str | None = None
    attributes: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class VectorContent:
    """Everything read from a KML: the features and what was left out, and why."""

    features: tuple[VectorFeature, ...]
    bounds: Bounds | None
    vertices: int = 0
    ignored: Mapping[str, int] = field(default_factory=dict)
    #: Invalid polygons (self intersections…) rebuilt as valid geometries.
    repaired: int = 0
    #: Rings that did not repeat their first vertex at the end and were closed.
    closed_rings: int = 0
    #: Features with more attributes than the cap; the rest were dropped.
    truncated_attributes: int = 0

    def count(self, family: GeometryFamily) -> int:
        return sum(1 for f in self.features if family in f.families)


KML_HEADER_BYTES = 4096

_KML_ROOT = re.compile(
    r"""\A\s*
        (?:<\?xml[^>]*\?>\s*)?                      # declaration
        (?:(?:<!--.*?-->|<\?[^>]*\?>)\s*)*          # comments, instructions
        (?:<!DOCTYPE[^\[>]*(?:\[.*?\])?\s*>\s*)?    # (rejected later, with its own message)
        (?:(?:<!--.*?-->|<\?[^>]*\?>)\s*)*
        <(?:[A-Za-z_][\w.\-]*:)?kml[\s/>]""",
    re.VERBOSE | re.DOTALL)


def _decode_header(header: bytes) -> str:
    if header.startswith(codecs.BOM_UTF8):
        return header[len(codecs.BOM_UTF8):].decode("utf-8", "replace")
    if header.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return header.decode("utf-16", "replace")
    return header.decode("utf-8", "replace")


def is_kml(header: bytes) -> bool:
    """Is the root element of the document `<kml>`? Only the first bytes are read."""
    if not header:
        return False
    return _KML_ROOT.match(_decode_header(header[:KML_HEADER_BYTES])) is not None

_DEFAULT_TITLE = "KML layer"


def title_from_filename(original_name: str | None) -> str:
    """Sanitized PRESENTATION text. Never used to build a path."""
    base = re.split(r"[\\/]", original_name or "")[-1].strip()
    if base.startswith("."):
        return _DEFAULT_TITLE
    dot = base.rfind(".")
    if dot > 0:
        base = base[:dot]
    clean = "".join(c if (unicodedata.category(c)[0] in "LN" or c in " ._-") else " " for c in base)
    clean = re.sub(r"\s+", " ", clean).strip(" ._-")
    return clean[:120].strip() or _DEFAULT_TITLE
