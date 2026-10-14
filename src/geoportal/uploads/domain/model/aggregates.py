"""Upload: a layer uploaded to a project, and its identity."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.shared.domain.value_objects import Extent, LayerName, LayerSlug, ReferenceSystem

from .value_objects import DataType, ProductType

UPLOAD_PREFIX = "upload-"
_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_RANDOM_LENGTH = 26


def new_upload_slug() -> LayerSlug:
    """Capability URL: «upload-» + 26 characters from a cryptographic generator
    (~134 bits). Not guessable ⇒ effectively private without sessions."""
    return LayerSlug(UPLOAD_PREFIX + "".join(secrets.choice(_ALPHABET) for _ in range(_RANDOM_LENGTH)))


@dataclass(frozen=True)
class Upload:
    id: int | None
    slug: LayerSlug
    layer_name: LayerName
    title: str
    native_crs: ReferenceSystem
    extent: Extent
    gsd_cm: Decimal | None
    bands: tuple[str, ...]
    file_sha256: str
    size_bytes: int
    source_ip: str | None
    created_at: datetime
    product_type: ProductType = ProductType.ORTHOMOSAIC
    data_type: DataType = DataType.UNKNOWN
    project_id: int | None = None
    flight_id: int | None = None

    def as_queryable_layer(self) -> RasterLayer:
        return RasterLayer(
            id=None, slug=self.slug, layer_name=self.layer_name, title=self.title,
            description=None, native_crs=self.native_crs, extent=self.extent,
            gsd_cm=self.gsd_cm, captured_on=None, sensor=None, is_published=True,
            bands=self.bands, plots=(),
        )
