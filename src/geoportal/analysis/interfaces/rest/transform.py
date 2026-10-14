"""Assembler from a pixel sample to its REST resource."""

from __future__ import annotations

from typing import Any

from geoportal.analysis.domain.model.value_objects import PixelSample


def pixel_sample_resource(s: PixelSample) -> dict[str, Any]:
    return {
        "slug": s.layer.value,
        "coordinate": {
            "wgs84": {"lon": s.coordinate.longitude, "lat": s.coordinate.latitude},
            "utm": None if s.utm is None else {
                "zone": s.utm.designation, "easting": s.utm.easting, "northing": s.utm.northing,
                "epsg": s.utm.crs.epsg_code},
        },
        "noData": s.no_data,
        "bands": [{"name": b.name, "value": b.value} for b in s.bands],
        "color": None if s.color is None else {"hex": s.color.hex, "rgb": s.color.rgb},
        "queriedAt": s.queried_at,
    }
