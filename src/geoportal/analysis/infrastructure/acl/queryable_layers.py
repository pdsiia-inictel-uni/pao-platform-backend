"""Anti-corruption layer: the analysis context queries the layers of the catalog."""

from __future__ import annotations

from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.catalog.domain.repositories import RasterLayerRepository
from geoportal.shared.domain.value_objects import LayerSlug


class CatalogLayers:
    """Implements QueryableLayers."""

    def __init__(self, catalog: RasterLayerRepository) -> None:
        self._catalog = catalog

    def find_queryable_by_slug(self, slug: LayerSlug) -> RasterLayer | None:
        return self._catalog.find_published_by_slug(slug)
