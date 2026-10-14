"""PostgreSQL connection pool (psycopg 3) with pgvector support."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

from pgvector.psycopg import register_vector
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .configuration import settings

log = logging.getLogger(__name__)

#: What every SQL repository receives: a factory of transactional connections.
Connections = Callable[[], AbstractContextManager[Connection]]

_pool: ConnectionPool | None = None


def _configure(conn: Connection) -> None:
    # The extension may not exist yet if the migrations have not been applied;
    # then the vector column does not exist either and there is nothing to adapt.
    try:
        register_vector(conn)
    except Exception:  # noqa: BLE001
        log.debug("pgvector not registered on this connection (pending migrations?)")
    conn.commit()


def open_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        cfg = settings()
        _pool = ConnectionPool(
            conninfo=cfg.database_url,
            min_size=1,
            max_size=cfg.database_pool_max,
            kwargs={"row_factory": dict_row},
            configure=_configure,
            open=True,
            timeout=10,
        )
        # A service that cannot talk to its database must fail at startup, not
        # stay up answering 500 to every request.
        _pool.wait(timeout=10)
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def connection() -> Iterator[Connection]:
    """Connection with a transaction: commits on exit, rolls back if something raises."""
    with open_pool().connection() as conn:
        yield conn


def database_reachable() -> bool:
    try:
        with connection() as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:  # noqa: BLE001 — for the health probe, any failure means «no»
        return False
