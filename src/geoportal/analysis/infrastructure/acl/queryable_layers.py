"""Anti-corruption layer: the analysis context sees catalog layers and uploads alike."""

from __future__ import annotations

from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.catalog.domain.repositories import RasterLayerRepository
from geoportal.shared.domain.value_objects import LayerSlug
from geoportal.uploads.domain.model.aggregates import UPLOAD_PREFIX
from geoportal.uploads.domain.repositories import UploadRepository


class CatalogAndUploads:
    """Implements `QueryableLayers`. The `upload-` prefix is reserved by a CHECK
    in the database, so both namespaces never collide."""

    def __init__(self, catalog: RasterLayerRepository, uploads: UploadRepository) -> None:
        self._catalog = catalog
        self._uploads = uploads

    def find_queryable_by_slug(self, slug: LayerSlug) -> RasterLayer | None:
        if slug.value.startswith(UPLOAD_PREFIX):
            upload = self._uploads.find_by_slug(slug)
            return upload.as_queryable_layer() if upload else None
        return self._catalog.find_published_by_slug(slug)
