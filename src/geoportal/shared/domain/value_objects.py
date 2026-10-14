"""Value Objects shared by several bounded contexts."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .exceptions import InvalidCoordinate, InvalidDomainValue

#: Format of every public identity (layers, uploads, projects). It is the same
#: rule the database enforces with a CHECK: no value accepted here can alter the
#: structure of a URL or of an OGC request.
SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$"
_SLUG = re.compile(SLUG_PATTERN)
_OGC_IDENTIFIER = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,62}$")


@dataclass(frozen=True)
class ReferenceSystem:
    """CRS identified by its EPSG code. No coordinate travels without one."""

    epsg_code: int

    def __post_init__(self) -> None:
        if not isinstance(self.epsg_code, int) or self.epsg_code <= 0:
            raise InvalidDomainValue("crs.invalid-epsg", value=self.epsg_code)

    @property
    def code(self) -> str:
        return f"EPSG:{self.epsg_code}"

    @property
    def is_geographic(self) -> bool:
        return self.epsg_code == 4326

    def __str__(self) -> str:
        return self.code


WGS84 = ReferenceSystem(4326)


@dataclass(frozen=True)
class Coordinate:
    """A point that cannot be separated from its CRS: it cannot be built from two loose floats."""

    x: float
    y: float
    crs: ReferenceSystem

    def __post_init__(self) -> None:
        if not (math.isfinite(self.x) and math.isfinite(self.y)):
            raise InvalidCoordinate("coordinate.not-finite")

    @staticmethod
    def wgs84(longitude: float, latitude: float) -> Coordinate:
        """The only entry point for coordinates coming from outside."""
        if not -180.0 <= longitude <= 180.0:
            raise InvalidCoordinate("coordinate.longitude-out-of-range", value=longitude)
        if not -90.0 <= latitude <= 90.0:
            raise InvalidCoordinate("coordinate.latitude-out-of-range", value=latitude)
        return Coordinate(longitude, latitude, WGS84)

    def _require_geographic(self) -> None:
        if not self.crs.is_geographic:
            raise InvalidCoordinate("coordinate.not-geographic", crs=self.crs.code)

    @property
    def longitude(self) -> float:
        self._require_geographic()
        return self.x

    @property
    def latitude(self) -> float:
        self._require_geographic()
        return self.y


@dataclass(frozen=True)
class Extent:
    """Rectangular envelope in a CRS. Decides whether a point falls in the useful area."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float
    crs: ReferenceSystem = WGS84

    def __post_init__(self) -> None:
        if self.min_x >= self.max_x or self.min_y >= self.max_y:
            raise InvalidDomainValue("extent.degenerate", min_x=self.min_x, min_y=self.min_y,
                                     max_x=self.max_x, max_y=self.max_y)

    @staticmethod
    def in_wgs84(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> Extent:
        return Extent(min_lon, min_lat, max_lon, max_lat, WGS84)

    def contains(self, point: Coordinate) -> bool:
        if point.crs.epsg_code != self.crs.epsg_code:
            raise InvalidDomainValue("extent.crs-mismatch", point_crs=point.crs.code,
                                     extent_crs=self.crs.code)
        return self.min_x <= point.x <= self.max_x and self.min_y <= point.y <= self.max_y

    @staticmethod
    def window_centered_on(center: Coordinate, half_side: float) -> Extent:
        """Base of the BBOX that goes with a GetFeatureInfo request."""
        if half_side <= 0:
            raise InvalidDomainValue("extent.window-not-positive")
        return Extent(center.x - half_side, center.y - half_side,
                      center.x + half_side, center.y + half_side, center.crs)

    def as_ogc_bbox(self) -> str:
        return f"{self.min_x},{self.min_y},{self.max_x},{self.max_y}"

    @property
    def width(self) -> float:
        return self.max_x - self.min_x


@dataclass(frozen=True)
class LayerSlug:
    """Public identity of a layer: the only thing the client can name (anti-SSRF)."""

    value: str

    def __post_init__(self) -> None:
        if not self.value or not self.value.strip():
            raise InvalidDomainValue("layer.slug-required")
        if not _SLUG.match(self.value):
            raise InvalidDomainValue("layer.slug-invalid")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class LayerName:
    """Qualified name in the map server (`workspace:layer`).

    INTERNAL value: it comes from the catalog, never from the request. The
    restricted pattern is the last barrier before embedding it in an outgoing
    URL to GeoServer.
    """

    workspace: str
    layer: str

    def __post_init__(self) -> None:
        for value, field in ((self.workspace, "workspace"), (self.layer, "layer")):
            if not value or not value.strip():
                raise InvalidDomainValue("layer-name.required", field=field)
            if not _OGC_IDENTIFIER.match(value):
                raise InvalidDomainValue("layer-name.invalid", field=field, value=value)

    @property
    def qualified(self) -> str:
        return f"{self.workspace}:{self.layer}"

    @staticmethod
    def from_qualified(value: str, default_workspace: str) -> LayerName:
        if ":" not in value:
            return LayerName(default_workspace, value)
        workspace, layer = value.split(":", 1)
        return LayerName(workspace, layer)

    def __str__(self) -> str:
        return self.qualified
