"""Queries of the curated catalog."""

from __future__ import annotations

from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.catalog.domain.repositories import RasterLayerRepository
from geoportal.shared.domain.exceptions import LayerNotFound
from geoportal.shared.domain.value_objects import LayerSlug


class RasterLayerQueryService:
    def __init__(self, repository: RasterLayerRepository) -> None:
        self._repository = repository

    def get_all_published(self) -> list[RasterLayer]:
        return self._repository.find_all_published()

    def get_published_by_slug(self, requested_slug: str) -> RasterLayer:
        slug = LayerSlug(requested_slug)
        layer = self._repository.find_published_by_slug(slug)
        if layer is None:
            raise LayerNotFound(slug.value)
        layer.require_queryable()
        return layer
