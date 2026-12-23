"""Aguajal geoportal — backend (modular monolith with domain-driven design)."""

from __future__ import annotations

import glob
import os

__version__ = "0.0.1"


def _prepare_libpq() -> None:
    """Makes libpq.dll visible to psycopg on Windows."""
    if os.name != "nt":
        return
    directory = os.environ.get("APP_LIBPQ_DIR")
    if not directory:
        candidates = sorted(glob.glob(r"C:\Program Files\PostgreSQL\*\bin\libpq.dll"),
                            reverse=True)
        directory = os.path.dirname(candidates[0]) if candidates else None
    if directory and os.path.isdir(directory):
        os.environ["PATH"] = directory + os.pathsep + os.environ.get("PATH", "")
        os.add_dll_directory(directory)


_prepare_libpq()
