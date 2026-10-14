"""Domain services of the pixel analysis."""

from __future__ import annotations

import math
from datetime import datetime

from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.shared.domain.value_objects import Coordinate

from .model.value_objects import (
    ALPHA,
    MINIMUM,
    BandValue,
    PixelSample,
    RgbaColor,
    UtmCoordinate,
    find_band,
)


class NoDataPixelPolicy:
    """«No data» —outside the flight, alpha 0 or sentinel values— is never shown
    as a black that looks like a measurement."""

    SENTINEL_THRESHOLD = 1e30

    def is_no_data(self, bands: list[BandValue]) -> bool:
        if not bands:
            return True
        alpha = find_band(bands, ALPHA)
        if alpha is not None and alpha.value == MINIMUM:
            return True
        values = [b for b in bands if b.name.upper() != ALPHA]
        return bool(values) and all(abs(b.value) >= self.SENTINEL_THRESHOLD for b in values)


class UtmConverter:
    """WGS84 → UTM with the Krüger series (sub-metre precision inside the zone)."""

    A = 6_378_137.0
    F = 1.0 / 298.257223563
    K0 = 0.9996
    FALSE_EASTING = 500_000.0
    FALSE_NORTHING_SOUTH = 10_000_000.0

    @staticmethod
    def zone_of(longitude: float) -> int:
        return min(60, max(1, math.floor((longitude + 180) / 6) + 1))

    def convert(self, point: Coordinate) -> UtmCoordinate:
        latitude, longitude = point.latitude, point.longitude
        zone = self.zone_of(longitude)
        lambda0 = math.radians((zone - 1) * 6 - 180 + 3)
        phi, lam = math.radians(latitude), math.radians(longitude)
        e = math.sqrt(self.F * (2 - self.F))
        e2 = e * e
        n = self.A / math.sqrt(1 - (e * math.sin(phi)) ** 2)
        t = math.tan(phi) ** 2
        c = (e * math.cos(phi)) ** 2 / (1 - e2)
        a = math.cos(phi) * (lam - lambda0)
        m = self.A * ((1 - e2 / 4 - 3 * e ** 4 / 64 - 5 * e ** 6 / 256) * phi
                      - (3 * e2 / 8 + 3 * e ** 4 / 32 + 45 * e ** 6 / 1024) * math.sin(2 * phi)
                      + (15 * e ** 4 / 256 + 45 * e ** 6 / 1024) * math.sin(4 * phi)
                      - (35 * e ** 6 / 3072) * math.sin(6 * phi))
        easting = self.K0 * n * (a + (1 - t + c) * a ** 3 / 6
                                 + (5 - 18 * t + t * t + 72 * c) * a ** 5 / 120) + self.FALSE_EASTING
        northing = self.K0 * (m + n * math.tan(phi) * (
            a ** 2 / 2 + (5 - t + 9 * c + 4 * c * c) * a ** 4 / 24
            + (61 - 58 * t + t * t + 600 * c) * a ** 6 / 720))
        south = latitude < 0
        if south:
            northing += self.FALSE_NORTHING_SOUTH
        return UtmCoordinate(zone, south, easting, northing)


class PixelSampleAssembler:
    def __init__(self, policy: NoDataPixelPolicy, converter: UtmConverter) -> None:
        self._policy = policy
        self._converter = converter

    def assemble(self, layer: RasterLayer, point: Coordinate, bands: list[BandValue],
                 queried_at: datetime) -> PixelSample:
        utm = self._converter.convert(point)
        if not layer.contains(point) or self._policy.is_no_data(bands):
            return PixelSample(layer.slug, point, utm, queried_at, (), None, True)
        return PixelSample(layer.slug, point, utm, queried_at, tuple(bands),
                           RgbaColor.from_bands(bands), False)
