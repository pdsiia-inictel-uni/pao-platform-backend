"""Persistencia del catálogo curado (SQL parametrizado sobre PostGIS)."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from decimal import Decimal

from psycopg import Connection

from geoportal.compartido.domain.vo import Extension, NombreCapa, SistemaReferencia, SlugCapa
from geoportal.contextos.catalogo.domain.modelo import CapaRaster, Hectarea, Parcela

Conexiones = Callable[[], AbstractContextManager[Connection]]

_SELECT = """
SELECT c.id, c.slug, c.workspace, c.nombre_capa, c.titulo, c.descripcion, c.srid_nativo,
       ST_XMin(c.extension_4326) AS min_x, ST_YMin(c.extension_4326) AS min_y,
       ST_XMax(c.extension_4326) AS max_x, ST_YMax(c.extension_4326) AS max_y,
       c.gsd_cm, c.fecha_captura, c.sensor, c.publicada,
       COALESCE((SELECT array_agg(b.nombre ORDER BY b.indice)
                   FROM banda_capa b WHERE b.capa_raster_id = c.id), '{}') AS bandas,
       COALESCE((SELECT json_agg(json_build_object('id', p.id, 'codigo', p.codigo,
                                                   'nombre', p.nombre,
                                                   'superficie_ha', p.superficie_ha)
                                 ORDER BY p.codigo)
                   FROM parcela p WHERE p.capa_raster_id = c.id), '[]') AS parcelas
  FROM capa_raster c
 WHERE c.publicada
"""


class CapaRasterSql:
    def __init__(self, conexion: Conexiones) -> None:
        self._conexion = conexion

    def listar_publicadas(self) -> list[CapaRaster]:
        with self._conexion() as conn:
            filas = conn.execute(_SELECT + " ORDER BY c.fecha_captura DESC NULLS LAST, c.id DESC"
                                 ).fetchall()
        return [_a_dominio(f) for f in filas]

    def buscar_publicada_por_slug(self, slug: SlugCapa) -> CapaRaster | None:
        with self._conexion() as conn:
            fila = conn.execute(_SELECT + " AND c.slug = %s", (slug.valor,)).fetchone()
        return _a_dominio(fila) if fila else None


def _a_dominio(f: dict) -> CapaRaster:
    return CapaRaster(
        id=f["id"],
        slug=SlugCapa(f["slug"]),
        nombre_capa=NombreCapa(f["workspace"], f["nombre_capa"]),
        titulo=f["titulo"],
        descripcion=f["descripcion"],
        srid_nativo=SistemaReferencia(f["srid_nativo"]),
        extension=Extension.en_wgs84(f["min_x"], f["min_y"], f["max_x"], f["max_y"]),
        gsd_cm=f["gsd_cm"],
        fecha_captura=f["fecha_captura"],
        sensor=f["sensor"],
        publicada=f["publicada"],
        bandas=tuple(f["bandas"]),
        parcelas=tuple(
            Parcela(p["id"], p["codigo"], p["nombre"],
                    Hectarea(Decimal(str(p["superficie_ha"] or 0))))
            for p in f["parcelas"]),
    )
