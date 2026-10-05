"""Persistencia de las capas subidas."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager

from psycopg import Connection

from geoportal.compartido.domain.vo import Extension, NombreCapa, SistemaReferencia, SlugCapa
from geoportal.contextos.cargas.domain.modelo import Carga
from geoportal.contextos.cargas.domain.vo import TipoDato, TipoProducto

Conexiones = Callable[[], AbstractContextManager[Connection]]

_SELECT = """
SELECT c.id, c.slug, c.workspace, c.nombre_capa, c.titulo, c.srid_nativo,
       ST_XMin(c.extension_4326) AS min_x, ST_YMin(c.extension_4326) AS min_y,
       ST_XMax(c.extension_4326) AS max_x, ST_YMax(c.extension_4326) AS max_y,
       c.gsd_cm, c.archivo_sha256, c.tamano_bytes, c.ip_origen, c.creado_en,
       c.tipo_producto, c.tipo_dato, c.proyecto_id, c.vuelo_id,
       COALESCE((SELECT array_agg(b.nombre ORDER BY b.indice)
                   FROM banda_carga b WHERE b.carga_id = c.id), '{}') AS bandas
  FROM carga c
"""


class CargaSql:
    def __init__(self, conexion: Conexiones) -> None:
        self._conexion = conexion

    def guardar(self, carga: Carga) -> Carga:
        e = carga.extension
        with self._conexion() as conn:
            fila = conn.execute(
                """
                INSERT INTO carga (slug, workspace, nombre_capa, titulo, srid_nativo,
                                   extension_4326, gsd_cm, archivo_sha256, tamano_bytes,
                                   ip_origen, creado_en, tipo_producto, tipo_dato, proyecto_id,
                                   vuelo_id)
                VALUES (%s, %s, %s, %s, %s, ST_MakeEnvelope(%s, %s, %s, %s, 4326), %s, %s, %s,
                        %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (carga.slug.valor, carga.nombre_capa.workspace, carga.nombre_capa.capa,
                 carga.titulo, carga.srid_nativo.codigo_epsg, e.min_x, e.min_y, e.max_x, e.max_y,
                 carga.gsd_cm, carga.archivo_sha256, carga.tamano_bytes, carga.ip_origen,
                 carga.creado_en, carga.tipo_producto.name, carga.tipo_dato.name,
                 carga.proyecto_id, carga.vuelo_id),
            ).fetchone()
            conn.cursor().executemany(
                "INSERT INTO banda_carga (carga_id, nombre, indice) VALUES (%s, %s, %s)",
                [(fila["id"], nombre, i) for i, nombre in enumerate(carga.bandas)])
        return self.buscar_por_slug(carga.slug)

    def buscar_por_slug(self, slug: SlugCapa) -> Carga | None:
        with self._conexion() as conn:
            fila = conn.execute(_SELECT + " WHERE c.slug = %s", (slug.valor,)).fetchone()
        return _a_dominio(fila) if fila else None

    def eliminar(self, slug: SlugCapa) -> bool:
        with self._conexion() as conn:
            return conn.execute("DELETE FROM carga WHERE slug = %s", (slug.valor,)).rowcount > 0

    def contar_de_origen(self, ip_origen: str | None) -> int:
        if not ip_origen or not ip_origen.strip():
            return 0
        with self._conexion() as conn:
            return conn.execute("SELECT count(*) AS n FROM carga WHERE ip_origen = %s",
                                (ip_origen,)).fetchone()["n"]


def _a_dominio(f: dict) -> Carga:
    return Carga(
        id=f["id"], slug=SlugCapa(f["slug"]),
        nombre_capa=NombreCapa(f["workspace"], f["nombre_capa"]), titulo=f["titulo"],
        srid_nativo=SistemaReferencia(f["srid_nativo"]),
        extension=Extension.en_wgs84(f["min_x"], f["min_y"], f["max_x"], f["max_y"]),
        gsd_cm=f["gsd_cm"], bandas=tuple(f["bandas"]), archivo_sha256=f["archivo_sha256"],
        tamano_bytes=f["tamano_bytes"], ip_origen=f["ip_origen"], creado_en=f["creado_en"],
        tipo_producto=TipoProducto.desde(f["tipo_producto"]),
        tipo_dato=TipoDato.desde(f["tipo_dato"]), proyecto_id=f["proyecto_id"],
        vuelo_id=f["vuelo_id"],
    )
