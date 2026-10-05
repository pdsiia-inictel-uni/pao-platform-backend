"""Pool de conexiones a PostgreSQL (psycopg 3) con soporte de pgvector."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from pgvector.psycopg import register_vector
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import ajustes

log = logging.getLogger(__name__)

_pool: ConnectionPool | None = None


def _configurar(conn: Connection) -> None:
    # La extensión puede no existir aún si las migraciones no se han aplicado;
    # en ese caso la columna vector tampoco existe y no hay nada que adaptar.
    try:
        register_vector(conn)
    except Exception:  # noqa: BLE001
        log.debug("pgvector no registrado en esta conexión (¿migraciones pendientes?)")
    conn.commit()


def abrir_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        cfg = ajustes()
        _pool = ConnectionPool(
            conninfo=cfg.database_url,
            min_size=1,
            max_size=cfg.database_pool_max,
            kwargs={"row_factory": dict_row},
            configure=_configurar,
            open=True,
            timeout=10,
        )
        # Un servicio que no puede hablar con su base de datos debe fallar el
        # arranque, no quedarse en pie devolviendo 500 a cada petición.
        _pool.wait(timeout=10)
    return _pool


def cerrar_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def conexion() -> Iterator[Connection]:
    """Conexión con transacción: confirma al salir, revierte si algo lanza."""
    with abrir_pool().connection() as conn:
        yield conn


def db_alcanzable() -> bool:
    try:
        with conexion() as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:  # noqa: BLE001 — para la sonda de salud, cualquier fallo es «no»
        return False
