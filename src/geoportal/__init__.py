"""Geoportal de aguajales — backend (monolito modular con diseño guiado por el dominio)."""

from __future__ import annotations

import glob
import os


def _preparar_libpq() -> None:
    """Hace visible `libpq.dll` a psycopg en Windows.

    En los equipos con Control de aplicaciones de Windows, la DLL que trae el
    paquete `psycopg-binary` queda bloqueada, así que psycopg usa su
    implementación en Python puro, que carga la `libpq` del sistema. La de la
    instalación de PostgreSQL está firmada y sí se admite.

    `APP_LIBPQ_DIR` la fija explícitamente; si no, se busca la instalación más
    reciente en la ruta estándar. En Linux (contenedores) no hace nada.
    """
    if os.name != "nt":
        return
    directorio = os.environ.get("APP_LIBPQ_DIR")
    if not directorio:
        candidatas = sorted(glob.glob(r"C:\Program Files\PostgreSQL\*\bin\libpq.dll"),
                            reverse=True)
        directorio = os.path.dirname(candidatas[0]) if candidatas else None
    if directorio and os.path.isdir(directorio):
        os.environ["PATH"] = directorio + os.pathsep + os.environ.get("PATH", "")
        os.add_dll_directory(directorio)


_preparar_libpq()
