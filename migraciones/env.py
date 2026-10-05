"""Entorno de Alembic. Única autoridad sobre el esquema (`public` y `rag`).

En el sistema Java había dos dueños —Flyway para `public` y Alembic para
`rag`— porque eran dos procesos. En el monolito hay uno solo, y con él un único
historial de migraciones: dos herramientas sobre la misma base acaban
discrepando sobre qué versión tiene.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

import geoportal  # noqa: F401 — prepara libpq en Windows antes de importar psycopg
from geoportal.compartido.infrastructure.config import ajustes

config = context.config


def run_migrations_offline() -> None:
    context.configure(url=ajustes().dsn_sqlalchemy, literal_binds=True,
                      version_table_schema="public")
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    motor = create_engine(ajustes().dsn_sqlalchemy, poolclass=pool.NullPool)
    with motor.connect() as conexion:
        context.configure(connection=conexion, version_table_schema="public")
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
