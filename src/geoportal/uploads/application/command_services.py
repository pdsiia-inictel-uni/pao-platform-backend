"""Command: validate, publish and register an uploaded layer.

Order of things and why:
  1. Per-IP occupation quota and declared size, before reading a byte.
  2. Save to disk checking the signature and the REAL size.
  3. Read the header (or convert the KMZ) and apply the policy.
  4. Publish in GeoServer.
  5. Register the row.
  6. Delete the temporary copy: the layer stays ONLY in GeoServer.
If something fails after step 2 it is COMPENSATED: whatever was published is
withdrawn from GeoServer. Without that there would be published layers without a
row —served to whoever guesses their name and impossible to withdraw from the API.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO

from geoportal.geoservices.application.outbound_services import LayerPublisher, PublishFormat
from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import LayerName, LayerSlug, ReferenceSystem
from geoportal.uploads.application.outbound_services import (
    GeoTiffInspector,
    KmzConverter,
    UploadStorage,
)
from geoportal.uploads.domain.model.aggregates import Upload, new_upload_slug
from geoportal.uploads.domain.model.value_objects import (
    ProductType,
    UploadFormat,
    title_from_filename,
)
from geoportal.uploads.domain.repositories import UploadRepository
from geoportal.uploads.domain.services import UploadPolicy

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class UploadedFile:
    original_name: str | None
    declared_size: int
    content: BinaryIO
    source_ip: str | None
    product_type: ProductType = ProductType.ORTHOMOSAIC
    project_id: int | None = None


@dataclass(frozen=True)
class AcceptedUpload:
    upload: Upload
    warnings: list[Message]


class UploadLayerCommandService:
    def __init__(self, repository: UploadRepository, storage: UploadStorage,
                 inspector: GeoTiffInspector, kmz_converter: KmzConverter,
                 publisher: LayerPublisher, policy: UploadPolicy, workspace: str,
                 clock: Callable[[], datetime]) -> None:
        self._repository = repository
        self._storage = storage
        self._inspector = inspector
        self._converter = kmz_converter
        self._publisher = publisher
        self._policy = policy
        self._workspace = workspace
        self._clock = clock

    def handle(self, file: UploadedFile) -> AcceptedUpload:
        now = self._clock()
        limits = self._policy.limits
        self._policy.require_quota(self._repository.count_by_source(file.source_ip))
        if file.declared_size:
            self._policy.require_admissible_size(file.declared_size)

        slug = new_upload_slug()
        name = LayerName(self._workspace, slug.value)
        published = False
        try:
            stored = self._storage.save(slug, file.content, limits.max_size_bytes)
            self._policy.require_admissible_size(stored.size_bytes)
            product = file.product_type

            if stored.format is UploadFormat.KMZ:
                converted = self._converter.convert(stored.path, slug)
                try:
                    metadata = converted.metadata
                    warnings = list(converted.warnings) + self._policy.validate(metadata, product)
                    self._publisher.publish(name, converted.file, PublishFormat.WORLDIMAGE)
                    published = True
                finally:
                    converted.close()
            else:
                metadata = self._inspector.inspect(stored.path)
                warnings = self._policy.validate(metadata, product)
                self._publisher.publish(name, stored.path, PublishFormat.GEOTIFF)
                published = True

            upload = self._repository.save(Upload(
                id=None, slug=slug, layer_name=name,
                title=title_from_filename(file.original_name),
                native_crs=ReferenceSystem(metadata.epsg_code),
                extent=metadata.wgs84_extent,
                gsd_cm=metadata.gsd_cm, bands=metadata.band_names,
                file_sha256=stored.sha256, size_bytes=stored.size_bytes,
                source_ip=file.source_ip, created_at=now, product_type=product,
                data_type=metadata.data_type, project_id=file.project_id,
            ))
            log.info("Upload accepted: slug=%s format=%s type=%s epsg=%s bands=%d data=%s "
                     "bytes=%d sha256=%s source=%s", slug.value, stored.format.name, product.name,
                     metadata.epsg_code, metadata.band_count, metadata.data_type.name,
                     stored.size_bytes, stored.sha256, file.source_ip)
            return AcceptedUpload(upload, warnings)
        except Exception as exc:
            self._compensate(slug, name, published, exc)
            raise
        finally:
            # With success or without it, the backend does not keep the layer.
            try:
                self._storage.delete(slug)
            except Exception:  # noqa: BLE001
                log.exception("The temporary copy of upload %s could not be deleted", slug.value)

    def _compensate(self, slug: LayerSlug, name: LayerName, published: bool,
                    cause: Exception) -> None:
        log.warning("Upload %s failed (%r); rolling back", slug.value, cause)
        if published:
            try:
                self._publisher.unpublish(name)
            except Exception:  # noqa: BLE001
                log.exception("Layer %s could not be withdrawn from GeoServer after a failed "
                              "upload", name.qualified)
