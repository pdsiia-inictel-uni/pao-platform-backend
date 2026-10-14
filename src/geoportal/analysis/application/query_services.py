"""Query: band values at one point of a layer."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from geoportal.analysis.application.outbound_services import PixelValues, QueryableLayers
from geoportal.analysis.domain.model.value_objects import PixelSample
from geoportal.analysis.domain.services import PixelSampleAssembler
from geoportal.shared.domain.exceptions import LayerNotFound
from geoportal.shared.domain.value_objects import Coordinate, LayerSlug


class PixelQueryService:
    def __init__(self, layers: QueryableLayers, values: PixelValues,
                 assembler: PixelSampleAssembler, clock: Callable[[], datetime]) -> None:
        self._layers = layers
        self._values = values
        self._assembler = assembler
        self._clock = clock

    def get_sample(self, slug: str, lon: float, lat: float) -> PixelSample:
        identity = LayerSlug(slug)
        point = Coordinate.wgs84(lon, lat)
        now = self._clock()
        layer = self._layers.find_queryable_by_slug(identity)
        if layer is None:
            raise LayerNotFound(identity.value)
        layer.require_queryable()
        # A point outside the extent does not bother the map server: the domain
        # already knows there is no information there.
        bands = self._values.query(layer, point) if layer.contains(point) else []
        return self._assembler.assemble(layer, point, bands, now)
