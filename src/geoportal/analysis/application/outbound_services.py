"""Ports the pixel analysis needs from other contexts and from the map server."""

from __future__ import annotations

from typing import Protocol

from geoportal.analysis.domain.model.value_objects import BandValue
from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.shared.domain.value_objects import Coordinate, LayerSlug


class QueryableLayers(Protocol):
    """Resolves a slug against the curated catalog OR against the uploads."""

    def find_queryable_by_slug(self, slug: LayerSlug) -> RasterLayer | None: ...


class PixelValues(Protocol):
    def query(self, layer: RasterLayer, point: Coordinate) -> list[BandValue]: ...
