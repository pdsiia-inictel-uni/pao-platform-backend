"""Pixel sample: bands, colour, «no data» and UTM coordinate."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

from geoportal.shared.domain.exceptions import InvalidDomainValue
from geoportal.shared.domain.value_objects import Coordinate, LayerSlug, ReferenceSystem

MINIMUM, MAXIMUM = 0, 255
RED, GREEN, BLUE, ALPHA = "RED_BAND", "GREEN_BAND", "BLUE_BAND", "ALPHA_BAND"


@dataclass(frozen=True)
class BandValue:
    name: str
    value: float

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise InvalidDomainValue("band.name-required")
        if not math.isfinite(self.value):
            raise InvalidDomainValue("band.value-not-finite", band=self.name)
        object.__setattr__(self, "name", self.name.strip())

    @property
    def is_octet(self) -> bool:
        return MINIMUM <= self.value <= MAXIMUM and self.value == round(self.value)


def find_band(bands: list[BandValue], name: str) -> BandValue | None:
    return next((b for b in bands if b.name.upper() == name), None)


@dataclass(frozen=True)
class RgbaColor:
    red: int
    green: int
    blue: int
    alpha: int

    def __post_init__(self) -> None:
        for value, name in ((self.red, "red"), (self.green, "green"),
                            (self.blue, "blue"), (self.alpha, "alpha")):
            if not MINIMUM <= value <= MAXIMUM:
                raise InvalidDomainValue("color.component-out-of-range", component=name, value=value)

    @staticmethod
    def from_bands(bands: list[BandValue]) -> RgbaColor | None:
        """Only with R, G and B present and in 8 bits. A 16-bit image or an index
        do NOT have a colour that can be shown as hex without making it up."""
        r, g, b = (find_band(bands, n) for n in (RED, GREEN, BLUE))
        a = find_band(bands, ALPHA)
        if r is None or g is None or b is None:
            return None
        if not (r.is_octet and g.is_octet and b.is_octet and (a is None or a.is_octet)):
            return None
        return RgbaColor(int(r.value), int(g.value), int(b.value), int(a.value) if a else MAXIMUM)

    @property
    def hex(self) -> str:
        return f"#{self.red:02X}{self.green:02X}{self.blue:02X}"

    @property
    def rgb(self) -> str:
        return f"rgb({self.red}, {self.green}, {self.blue})"


@dataclass(frozen=True)
class UtmCoordinate:
    zone: int
    southern_hemisphere: bool
    easting: float
    northing: float

    def __post_init__(self) -> None:
        if not 1 <= self.zone <= 60:
            raise InvalidDomainValue("utm.zone-out-of-range", zone=self.zone)

    @property
    def crs(self) -> ReferenceSystem:
        return ReferenceSystem((32700 if self.southern_hemisphere else 32600) + self.zone)

    @property
    def designation(self) -> str:
        return f"{self.zone}{'S' if self.southern_hemisphere else 'N'}"


@dataclass(frozen=True)
class PixelSample:
    layer: LayerSlug
    coordinate: Coordinate
    utm: UtmCoordinate | None
    queried_at: datetime
    bands: tuple[BandValue, ...] = field(default_factory=tuple)
    color: RgbaColor | None = None
    no_data: bool = False
