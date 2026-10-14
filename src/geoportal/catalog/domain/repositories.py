"""Repositories of the curated catalog."""

from __future__ import annotations

from typing import Protocol

from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.shared.domain.value_objects import LayerSlug


class RasterLayerRepository(Protocol):
    def find_all_published(self) -> list[RasterLayer]: ...

    def find_published_by_slug(self, slug: LayerSlug) -> RasterLayer | None: ...
