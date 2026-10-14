"""Raster Layer of the curated catalog."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from geoportal.shared.domain.exceptions import LayerNotFound
from geoportal.shared.domain.value_objects import (
    Coordinate,
    Extent,
    LayerName,
    LayerSlug,
    ReferenceSystem,
)

from .entities import Plot
from .value_objects import ZERO_HECTARES, Hectares


@dataclass(frozen=True)
class RasterLayer:
    """Queryable orthophoto. It is also how an uploaded layer is queried."""

    id: int | None
    slug: LayerSlug
    layer_name: LayerName
    title: str
    description: str | None
    native_crs: ReferenceSystem
    extent: Extent
    gsd_cm: Decimal | None
    captured_on: date | None
    sensor: str | None
    is_published: bool
    bands: tuple[str, ...] = field(default_factory=tuple)
    plots: tuple[Plot, ...] = field(default_factory=tuple)

    def contains(self, point: Coordinate) -> bool:
        return self.extent.contains(point)

    def require_queryable(self) -> None:
        """Defense in depth: even if the repository already filters, an
        unpublished layer does not exist for the API."""
        if not self.is_published:
            raise LayerNotFound(self.slug.value)

    @property
    def total_area(self) -> Hectares:
        total = ZERO_HECTARES
        for plot in self.plots:
            total = total.plus(plot.area)
        return total
