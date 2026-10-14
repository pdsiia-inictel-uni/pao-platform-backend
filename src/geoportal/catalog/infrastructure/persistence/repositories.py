"""Persistence of the curated catalog (parameterized SQL over PostGIS)."""

from __future__ import annotations

from decimal import Decimal

from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.catalog.domain.model.entities import Plot
from geoportal.catalog.domain.model.value_objects import Hectares
from geoportal.shared.domain.value_objects import Extent, LayerName, LayerSlug, ReferenceSystem
from geoportal.shared.infrastructure.database import Connections

_SELECT = """
SELECT l.id, l.slug, l.workspace, l.layer_name, l.title, l.description, l.native_srid,
       ST_XMin(l.extent_4326) AS min_x, ST_YMin(l.extent_4326) AS min_y,
       ST_XMax(l.extent_4326) AS max_x, ST_YMax(l.extent_4326) AS max_y,
       l.gsd_cm, l.captured_on, l.sensor, l.is_published,
       COALESCE((SELECT array_agg(b.name ORDER BY b.band_index)
                   FROM raster_layer_bands b WHERE b.raster_layer_id = l.id), '{}') AS bands,
       COALESCE((SELECT json_agg(json_build_object('id', p.id, 'code', p.code, 'name', p.name,
                                                   'area_ha', p.area_ha)
                                 ORDER BY p.code)
                   FROM plots p WHERE p.raster_layer_id = l.id), '[]') AS plots
  FROM raster_layers l
 WHERE l.is_published
"""


class SqlRasterLayerRepository:
    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def find_all_published(self) -> list[RasterLayer]:
        with self._connection() as conn:
            rows = conn.execute(_SELECT + " ORDER BY l.captured_on DESC NULLS LAST, l.id DESC"
                                ).fetchall()
        return [_to_domain(r) for r in rows]

    def find_published_by_slug(self, slug: LayerSlug) -> RasterLayer | None:
        with self._connection() as conn:
            row = conn.execute(_SELECT + " AND l.slug = %s", (slug.value,)).fetchone()
        return _to_domain(row) if row else None


def _to_domain(r: dict) -> RasterLayer:
    return RasterLayer(
        id=r["id"],
        slug=LayerSlug(r["slug"]),
        layer_name=LayerName(r["workspace"], r["layer_name"]),
        title=r["title"],
        description=r["description"],
        native_crs=ReferenceSystem(r["native_srid"]),
        extent=Extent.in_wgs84(r["min_x"], r["min_y"], r["max_x"], r["max_y"]),
        gsd_cm=r["gsd_cm"],
        captured_on=r["captured_on"],
        sensor=r["sensor"],
        is_published=r["is_published"],
        bands=tuple(r["bands"]),
        plots=tuple(Plot(p["id"], p["code"], p["name"], Hectares(Decimal(str(p["area_ha"] or 0))))
                    for p in r["plots"]),
    )
