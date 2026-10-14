"""API of the curated catalog and of the pixel query."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from geoportal.analysis.interfaces.rest.transform import pixel_sample_resource
from geoportal.catalog.interfaces.rest.transform import (
    layer_detail_resource,
    layer_summary_resource,
)
from geoportal.container import Services, services
from geoportal.shared.domain.value_objects import SLUG_PATTERN
from geoportal.shared.interfaces.rest.localization import localized_json

router = APIRouter(prefix="/api/v1/layers", tags=["Raster layers"])

Slug = Annotated[str, Path(pattern=SLUG_PATTERN,
                           description="Public identifier: lowercase letters, digits and hyphens")]
_CACHE = {"Cache-Control": "max-age=300, public"}


@router.get("", summary="Lists the published raster layers")
def get_all(s: Services = Depends(services)):
    return localized_json([layer_summary_resource(layer)
                           for layer in s.raster_layers.get_all_published()], headers=_CACHE)


@router.get("/{slug}", summary="Detailed card of a raster layer")
def get_by_slug(slug: Slug, s: Services = Depends(services)):
    return localized_json(layer_detail_resource(s.raster_layers.get_published_by_slug(slug)),
                          headers=_CACHE)


@router.get("/{slug}/pixel", summary="Band values at a point",
            description="Accepts catalog layers and layers uploaded to a project (`upload-…`).")
def get_pixel(slug: Slug,
              lon: Annotated[float, Query(ge=-180, le=180, description="WGS84 longitude")],
              lat: Annotated[float, Query(ge=-90, le=90, description="WGS84 latitude")],
              s: Services = Depends(services)):
    return localized_json(pixel_sample_resource(s.pixels.get_sample(slug, lon, lat)),
                          headers={"Cache-Control": "no-store"})
