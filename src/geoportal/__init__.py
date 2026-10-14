"""Aguajal geoportal — backend (modular monolith with domain-driven design)."""

from __future__ import annotations

import glob
import os


def _prepare_libpq() -> None:
    """Makes `libpq.dll` visible to psycopg on Windows.

    On machines with Windows Application Control, the DLL shipped by the
    `psycopg-binary` package is blocked, so psycopg uses its pure Python
    implementation, which loads the system `libpq`. The one of the PostgreSQL
    installation is signed and is allowed.

    `APP_LIBPQ_DIR` sets it explicitly; otherwise the most recent installation in
    the standard path is used. On Linux (containers) it does nothing.
    """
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
