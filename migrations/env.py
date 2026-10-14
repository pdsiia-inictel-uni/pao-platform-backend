"""Alembic environment. The only authority over the schema (`public` and `rag`).

A modular monolith has a single process and, with it, a single migration
history: two tools over the same database end up disagreeing about its version.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

import geoportal  # noqa: F401 — prepares libpq on Windows before importing psycopg
from geoportal.shared.infrastructure.configuration import settings

config = context.config


def run_migrations_offline() -> None:
    context.configure(url=settings().sqlalchemy_dsn, literal_binds=True,
                      version_table_schema="public")
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(settings().sqlalchemy_dsn, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, version_table_schema="public")
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
