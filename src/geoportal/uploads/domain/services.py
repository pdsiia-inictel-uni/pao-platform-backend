"""Admission policy of the uploaded layers."""

from __future__ import annotations

from dataclasses import dataclass

from geoportal.shared.domain.messages import Message
from geoportal.uploads.domain.exceptions import UploadQuotaExceeded, UploadRejected
from geoportal.uploads.domain.model.value_objects import (
    CrsStatus,
    GeoTiffMetadata,
    ProductType,
    UploadLimits,
)

_PERU = (-81.5, -68.5, -18.6, 0.2)  # lon_min, lon_max, lat_min, lat_max


@dataclass(frozen=True)
class UploadPolicy:
    """What is admitted and which warnings it deserves. Everything the user can
    fix is rejected with a message that tells them how."""

    limits: UploadLimits

    def require_admissible_size(self, size_bytes: int) -> None:
        if size_bytes <= 0:
            raise UploadRejected("upload.empty")
        if size_bytes > self.limits.max_size_bytes:
            raise UploadRejected("upload.too-large", max_mb=self.limits.max_size_mb)

    def require_quota(self, published: int) -> None:
        if published >= self.limits.max_uploads_per_source:
            raise UploadQuotaExceeded(self.limits.max_uploads_per_source)

    def validate(self, metadata: GeoTiffMetadata,
                 product: ProductType = ProductType.ORTHOMOSAIC) -> list[Message]:
        self._require_reasonable_dimensions(metadata)
        self._require_admissible_bands(metadata, product)
        self._require_reference_system(metadata)
        self._require_coherent_extent(metadata)
        return self._warnings(metadata, product)

    def _require_reasonable_dimensions(self, m: GeoTiffMetadata) -> None:
        if m.width_px <= 0 or m.height_px <= 0:
            raise UploadRejected("upload.invalid-dimensions")
        if m.total_pixels > self.limits.max_pixels:
            raise UploadRejected("upload.too-many-megapixels",
                                 megapixels=m.total_pixels // 1_000_000,
                                 maximum=self.limits.max_megapixels)

    def _require_admissible_bands(self, m: GeoTiffMetadata, product: ProductType) -> None:
        bands = m.band_count
        if bands > 0 and m.is_single_band:
            if m.with_palette or product is ProductType.VEGETATION_INDEX:
                return
            raise UploadRejected("upload.single-band-not-color", bands=bands,
                                 minimum=self.limits.min_bands, product=product.name_for(1))
        if bands < self.limits.min_bands:
            raise UploadRejected("upload.too-few-bands", bands=bands, minimum=self.limits.min_bands)
        if bands > self.limits.max_bands:
            raise UploadRejected("upload.too-many-bands", bands=bands,
                                 maximum=self.limits.max_bands)

    @staticmethod
    def _require_reference_system(m: GeoTiffMetadata) -> None:
        if m.crs_status is CrsStatus.MISSING:
            raise UploadRejected("upload.no-crs")
        if m.crs_status is CrsStatus.NOT_RESOLVABLE:
            raise UploadRejected("upload.crs-not-resolvable")
        if m.epsg_code is None or m.epsg_code <= 0:
            raise UploadRejected("upload.crs-unreadable")

    @staticmethod
    def _require_coherent_extent(m: GeoTiffMetadata) -> None:
        e = m.wgs84_extent
        if e is None:
            raise UploadRejected("upload.extent-unknown")
        if not (e.min_x >= -180 and e.max_x <= 180 and e.min_y >= -90 and e.max_y <= 90):
            raise UploadRejected("upload.extent-out-of-world", epsg=m.epsg_code)

    @staticmethod
    def _warnings(m: GeoTiffMetadata, product: ProductType) -> list[Message]:
        warnings: list[Message] = []
        if m.is_single_band:
            if (product is ProductType.VEGETATION_INDEX and not m.with_palette
                    and not m.data_type.is_decimal):
                warnings.append(Message.of("upload.warning.index-not-decimal",
                                           data_type=m.data_type.description))
        else:
            if not m.has_alpha_channel:
                warnings.append(Message.of("upload.warning.no-alpha"))
            if m.data_type.exceeds_eight_bits:
                warnings.append(Message.of("upload.warning.more-than-8-bits", bits=m.data_type.bits))
            if product is ProductType.VEGETATION_INDEX:
                warnings.append(Message.of("upload.warning.index-already-colored"))
        e = m.wgs84_extent
        if e is not None and not (e.max_x >= _PERU[0] and e.min_x <= _PERU[1]
                                  and e.max_y >= _PERU[2] and e.min_y <= _PERU[3]):
            warnings.append(Message.of("upload.warning.outside-peru"))
        if m.gsd_cm is None:
            warnings.append(Message.of("upload.warning.no-resolution"))
        return warnings
