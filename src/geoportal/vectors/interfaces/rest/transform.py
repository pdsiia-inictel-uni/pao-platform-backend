"""Assemblers from vector layers to REST resources."""

from __future__ import annotations

from typing import Any

from geoportal.vectors.domain.model.aggregates import VectorLayer


def vector_layer_resource(layer: VectorLayer, project_id: int) -> dict[str, Any]:
    b = layer.bounds
    return {
        "slug": layer.slug.value, "title": layer.title, "kind": "VECTOR",
        "featureCount": layer.feature_count, "pointCount": layer.point_count,
        "lineCount": layer.line_count, "polygonCount": layer.polygon_count,
        "extent": {"minLon": b.min_lon, "minLat": b.min_lat,
                   "maxLon": b.max_lon, "maxLat": b.max_lat},
        "createdAt": layer.created_at,
        "featuresUrl": f"/api/v1/projects/{project_id}/vector-layers/{layer.slug.value}"
                       "/features.geojson",
    }
