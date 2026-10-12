"""Persistencia de proyectos."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager

from psycopg import Connection

from geoportal.contextos.proyectos.domain.modelo import Proyecto, ProyectoConResumen

Conexiones = Callable[[], AbstractContextManager[Connection]]


class ProyectoSql:
    def __init__(self, conexion: Conexiones) -> None:
        self._conexion = conexion

    def listar(self) -> list[ProyectoConResumen]:
        with self._conexion() as conn:
            filas = conn.execute("""
                SELECT p.id, p.slug, p.nombre, p.descripcion, p.creado_en,
                       (SELECT count(*) FROM vuelo v WHERE v.proyecto_id = p.id) AS vuelos,
                       (SELECT count(*) FROM rag.report r
                         WHERE r.project_id = p.id AND r.status = 'READY') AS con_reporte,
                       (SELECT count(*) FROM carga c WHERE c.proyecto_id = p.id) AS ortofotos
                  FROM proyecto p
                 ORDER BY p.creado_en DESC
            """).fetchall()
        return [ProyectoConResumen(_a_dominio(f), f["vuelos"], f["con_reporte"], f["ortofotos"])
                for f in filas]

    def buscar_por_id(self, proyecto_id: int) -> Proyecto | None:
        with self._conexion() as conn:
            fila = conn.execute("SELECT id, slug, nombre, descripcion, creado_en FROM proyecto "
                                "WHERE id = %s", (proyecto_id,)).fetchone()
        return _a_dominio(fila) if fila else None

    def existe_slug(self, slug: str) -> bool:
        with self._conexion() as conn:
            return conn.execute("SELECT 1 FROM proyecto WHERE slug = %s", (slug,)).fetchone() is not None

    def guardar(self, proyecto: Proyecto, slug: str) -> Proyecto:
        with self._conexion() as conn:
            fila = conn.execute(
                "INSERT INTO proyecto (slug, nombre, descripcion) VALUES (%s, %s, %s) "
                "RETURNING id, slug, nombre, descripcion, creado_en",
                (slug, proyecto.nombre, proyecto.descripcion)).fetchone()
        return _a_dominio(fila)

    def contenido(self, proyecto_id: int) -> dict[str, int]:
        with self._conexion() as conn:
            return conn.execute("""
                SELECT (SELECT count(*) FROM vuelo WHERE proyecto_id = %(p)s) AS vuelos,
                       (SELECT count(*) FROM rag.report WHERE project_id = %(p)s) AS reportes,
                       (SELECT count(*) FROM rag.fragmento WHERE project_id = %(p)s) AS fragmentos,
                       (SELECT count(*) FROM rag.chat_message m
                          JOIN rag.chat_session s ON s.id = m.session_id
                         WHERE s.project_id = %(p)s) AS mensajes
            """, {"p": proyecto_id}).fetchone()

    def eliminar(self, proyecto_id: int) -> bool:
        """Borra en cascada vuelos, reportes, datos extraídos y fragmentos. Las
        capas quedan con proyecto_id NULL: su retirada de GeoServer la hace el
        caso de uso ANTES de llegar aquí."""
        with self._conexion() as conn:
            return conn.execute("DELETE FROM proyecto WHERE id = %s", (proyecto_id,)).rowcount > 0


def _a_dominio(f: dict) -> Proyecto:
    return Proyecto(f["id"], f["slug"], f["nombre"], f["descripcion"], f["creado_en"])
