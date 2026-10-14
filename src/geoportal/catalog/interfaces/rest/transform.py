"""Assemblers from catalog entities to REST resources."""

from __future__ import annotations

from typing import Any

from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.shared.domain.value_objects import Extent


def extent_resource(extent: Extent) -> dict[str, float]:
    return {"minLon": extent.min_x, "minLat": extent.min_y,
            "maxLon": extent.max_x, "maxLat": extent.max_y}


def layer_summary_resource(layer: RasterLayer) -> dict[str, Any]:
    return {
        "slug": layer.slug.value,
        "title": layer.title,
        "wmsLayer": layer.layer_name.qualified,
        "nativeSrid": layer.native_crs.epsg_code,
        "extent": extent_resource(layer.extent),
        "gsdCm": layer.gsd_cm,
        "capturedOn": layer.captured_on,
    }


def layer_detail_resource(layer: RasterLayer) -> dict[str, Any]:
    return {
        **layer_summary_resource(layer),
        "description": layer.description,
        "sensor": layer.sensor,
        "bands": list(layer.bands),
        "plots": [{"code": p.code, "name": p.name, "areaHa": p.area.value} for p in layer.plots],
        "totalAreaHa": layer.total_area.value,
    }
