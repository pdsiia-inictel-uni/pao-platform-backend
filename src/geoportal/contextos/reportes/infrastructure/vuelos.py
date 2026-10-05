"""Vuelos del proyecto y capas asociadas (SQL)."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date

from psycopg import Connection

from geoportal.compartido.domain.vo import Extension
from geoportal.contextos.reportes.application.puertos import (
    EnvolventeDelProyecto,
    OrtofotoDelProyecto,
)
from geoportal.contextos.reportes.domain.modelo import RasterPublicado, VueloBasico

Conexiones = Callable[[], AbstractContextManager[Connection]]


def _vuelo(f: dict | None) -> VueloBasico | None:
    return VueloBasico(f["id"], f["codigo"], f["fecha_captura"]) if f else None


class VuelosSql:
    def __init__(self, conexion: Conexiones) -> None:
        self._conexion = conexion

    def por_id(self, proyecto_id: int, vuelo_id: int) -> VueloBasico | None:
        with self._conexion() as conn:
            return _vuelo(conn.execute(
                "SELECT id, codigo, fecha_captura FROM vuelo WHERE id = %s AND proyecto_id = %s",
                (vuelo_id, proyecto_id)).fetchone())

    def por_codigo(self, proyecto_id: int, codigo: str) -> VueloBasico | None:
        with self._conexion() as conn:
            return _vuelo(conn.execute(
                "SELECT id, codigo, fecha_captura FROM vuelo WHERE proyecto_id = %s AND codigo = %s",
                (proyecto_id, codigo)).fetchone())

    def encontrar_o_crear(self, proyecto_id: int, codigo: str, zona: str | None,
                          version: str | None, fecha_captura: date | None,
                          carpeta_origen: str | None) -> tuple[VueloBasico, bool]:
        with self._conexion() as conn:
            creado = conn.execute(
                """
                INSERT INTO vuelo (proyecto_id, codigo, zona, version, fecha_captura, carpeta_origen)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (proyecto_id, codigo) DO NOTHING
                RETURNING id
                """,
                (proyecto_id, codigo, zona, version, fecha_captura,
                 (carpeta_origen or "")[:255] or None)).fetchone() is not None
        vuelo = self.por_codigo(proyecto_id, codigo)
        if vuelo is None:
            raise RuntimeError(f"no se pudo crear el vuelo {codigo}")
        return vuelo, creado

    def cuantos(self, proyecto_id: int) -> int:
        with self._conexion() as conn:
            return conn.execute("SELECT count(*) AS n FROM vuelo WHERE proyecto_id = %s",
                                (proyecto_id,)).fetchone()["n"]

    def unico(self, proyecto_id: int) -> VueloBasico | None:
        with self._conexion() as conn:
            filas = conn.execute("SELECT id, codigo, fecha_captura FROM vuelo "
                                 "WHERE proyecto_id = %s LIMIT 2", (proyecto_id,)).fetchall()
        return _vuelo(filas[0]) if len(filas) == 1 else None


class RastersSql:
    def __init__(self, conexion: Conexiones) -> None:
        self._conexion = conexion

    def rasters_de(self, vuelo_id: int) -> list[RasterPublicado]:
        with self._conexion() as conn:
            filas = conn.execute(
                """
                SELECT slug, titulo, ST_XMin(extension_4326) AS a, ST_YMin(extension_4326) AS b,
                       ST_XMax(extension_4326) AS c, ST_YMax(extension_4326) AS d
                  FROM carga WHERE vuelo_id = %s ORDER BY creado_en
                """, (vuelo_id,)).fetchall()
        return [RasterPublicado(f["slug"], f["titulo"],
                                Extension.en_wgs84(f["a"], f["b"], f["c"], f["d"])) for f in filas]

    def ortofotos_del_proyecto(self, proyecto_id: int) -> list[OrtofotoDelProyecto]:
        with self._conexion() as conn:
            filas = conn.execute(
                """
                SELECT c.slug, c.titulo, c.workspace || ':' || c.nombre_capa AS wms, c.srid_nativo,
                       ST_XMin(c.extension_4326) AS a, ST_YMin(c.extension_4326) AS b,
                       ST_XMax(c.extension_4326) AS c2, ST_YMax(c.extension_4326) AS d,
                       c.gsd_cm, v.id AS vuelo_id, v.codigo, v.fecha_captura,
                       c.tipo_producto, c.tipo_dato,
                       (SELECT count(*) FROM banda_carga b WHERE b.carga_id = c.id) AS bandas
                  FROM carga c LEFT JOIN vuelo v ON v.id = c.vuelo_id
                 WHERE c.proyecto_id = %s
                 ORDER BY v.fecha_captura DESC NULLS LAST, c.creado_en DESC
                """, (proyecto_id,)).fetchall()
        return [OrtofotoDelProyecto(f["slug"], f["titulo"], f["wms"], f["srid_nativo"], f["a"],
                                    f["b"], f["c2"], f["d"], f["gsd_cm"], f["vuelo_id"],
                                    f["codigo"], f["fecha_captura"], f["tipo_producto"],
                                    f["tipo_dato"], f["bandas"]) for f in filas]

    def asociar(self, slug: str, vuelo_id: int, proyecto_id: int) -> bool:
        with self._conexion() as conn:
            return conn.execute(
                """
                UPDATE carga c SET vuelo_id = v.id
                  FROM vuelo v
                 WHERE v.id = %s AND v.proyecto_id = %s AND c.slug = %s
                   AND c.proyecto_id = v.proyecto_id
                """, (vuelo_id, proyecto_id, slug)).rowcount > 0

    def envolvente_del_proyecto(self, proyecto_id: int) -> EnvolventeDelProyecto | None:
        with self._conexion() as conn:
            f = conn.execute(
                """
                SELECT ST_XMin(u) AS a, ST_YMin(u) AS b, ST_XMax(u) AS c, ST_YMax(u) AS d,
                       ST_X(ST_Centroid(u)) AS cx, ST_Y(ST_Centroid(u)) AS cy,
                       ST_Area(u::geography) / 10000.0 AS ha
                  FROM (SELECT ST_Union(extension_4326) AS u FROM carga WHERE proyecto_id = %s) s
                 WHERE u IS NOT NULL
                """, (proyecto_id,)).fetchone()
        if f is None:
            return None
        return EnvolventeDelProyecto(f["a"], f["b"], f["c"], f["d"], f["cx"], f["cy"], float(f["ha"]))
