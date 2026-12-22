"""Persistence of the vector layers: PostGIS, no map server involved."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from psycopg import errors
from psycopg.types.json import Jsonb

from geoportal.shared.domain.value_objects import LayerSlug
from geoportal.shared.infrastructure.database import Connections
from geoportal.vectors.domain.exceptions import VectorLayerAlreadyUploaded
from geoportal.vectors.domain.model.aggregates import VectorLayer
from geoportal.vectors.domain.model.value_objects import Bounds, VectorFeature

_SELECT = """
SELECT id, slug, project_id, title, feature_count, point_count, line_count, polygon_count,
       min_lon, min_lat, max_lon, max_lat, file_sha256, size_bytes, source_ip, created_at
  FROM vector_layers
"""

#: Decimals of the GeoJSON coordinates: 7 decimals of a degree are ~1 cm.
_PRECISION = 7


class SqlVectorLayerRepository:
    """Implements `VectorLayerRepository`."""

    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def save(self, layer: VectorLayer, features: Sequence[VectorFeature]) -> VectorLayer:
        try:
            self._insert(layer, features)
        except errors.UniqueViolation as exc:
            if exc.diag.constraint_name == "uk_vector_layers_project":
                raise VectorLayerAlreadyUploaded() from exc
            raise
        saved = self.find(layer.project_id, layer.slug)
        if saved is None:
            raise RuntimeError(f"vector layer {layer.slug.value} could not be read back")
        return saved

    def _insert(self, layer: VectorLayer, features: Sequence[VectorFeature]) -> None:
        b = layer.bounds
        with self._connection() as conn:
            row = conn.execute(
                """
                INSERT INTO vector_layers (slug, project_id, title, feature_count, point_count,
                                           line_count, polygon_count, min_lon, min_lat, max_lon,
                                           max_lat, file_sha256, size_bytes, source_ip, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (layer.slug.value, layer.project_id, layer.title, layer.feature_count,
                 layer.point_count, layer.line_count, layer.polygon_count, b.min_lon, b.min_lat,
                 b.max_lon, b.max_lat, layer.file_sha256, layer.size_bytes, layer.source_ip,
                 layer.created_at)).fetchone()
            # ST_Force2D: the reader already drops the altitude; this guarantees it.
            conn.cursor().executemany(
                """
                INSERT INTO vector_features (vector_layer_id, position, name, description,
                                             attributes, geom)
                VALUES (%s, %s, %s, %s, %s,
                        ST_Force2D(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)))
                """,
                [(row["id"], position, f.name, f.description, Jsonb(dict(f.attributes)),
                  json.dumps(f.geometry)) for position, f in enumerate(features)])

    def of_project(self, project_id: int) -> list[VectorLayer]:
        with self._connection() as conn:
            rows = conn.execute(_SELECT + " WHERE project_id = %s ORDER BY created_at DESC, id DESC",
                                (project_id,)).fetchall()
        return [_to_domain(r) for r in rows]

    def find(self, project_id: int, slug: LayerSlug) -> VectorLayer | None:
        with self._connection() as conn:
            row = conn.execute(_SELECT + " WHERE project_id = %s AND slug = %s",
                               (project_id, slug.value)).fetchone()
        return _to_domain(row) if row else None

    def features(self, layer_id: int) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT position, name, description, attributes,
                       ST_AsGeoJSON(geom, {_PRECISION}) AS geometry
                  FROM vector_features WHERE vector_layer_id = %s ORDER BY position
                """, (layer_id,)).fetchall()
        return [{"type": "Feature", "id": r["position"], "geometry": json.loads(r["geometry"]),
                 "properties": {"name": r["name"], "description": r["description"],
                                "attributes": r["attributes"] or {}}}
                for r in rows]

    def attribute_counts(self, project_id: int, attribute: str) -> dict[str, int]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT f.attributes ->> %s AS value, count(*) AS n
                  FROM vector_features f JOIN vector_layers l ON l.id = f.vector_layer_id
                 WHERE l.project_id = %s AND f.attributes ->> %s IS NOT NULL
                 GROUP BY 1
                """, (attribute, project_id, attribute)).fetchall()
        return {r["value"]: r["n"] for r in rows}

    def delete(self, project_id: int, slug: LayerSlug) -> bool:
        with self._connection() as conn:
            return conn.execute("DELETE FROM vector_layers WHERE project_id = %s AND slug = %s",
                                (project_id, slug.value)).rowcount > 0

    def count_by_source(self, source_ip: str | None) -> int:
        if not source_ip or not source_ip.strip():
            return 0
        with self._connection() as conn:
            return conn.execute("SELECT count(*) AS n FROM vector_layers WHERE source_ip = %s",
                                (source_ip,)).fetchone()["n"]


def _to_domain(r: dict) -> VectorLayer:
    return VectorLayer(
        id=r["id"], slug=LayerSlug(r["slug"]), project_id=r["project_id"], title=r["title"],
        feature_count=r["feature_count"], point_count=r["point_count"],
        line_count=r["line_count"], polygon_count=r["polygon_count"],
        bounds=Bounds(r["min_lon"], r["min_lat"], r["max_lon"], r["max_lat"]),
        file_sha256=r["file_sha256"], size_bytes=r["size_bytes"], source_ip=r["source_ip"],
        created_at=r["created_at"],
    )
