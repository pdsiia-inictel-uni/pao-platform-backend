"""Vuelve a indexar los reportes ya extraídos (búsqueda semántica).

Hace falta tras cambiar el troceado de fragmentos o el modelo de embeddings (si
cambia la dimensión, antes hay que crear una migración para la columna).

    .venv\\Scripts\\python.exe scripts\\reindexar.py            # todos los reportes READY
    .venv\\Scripts\\python.exe scripts\\reindexar.py 3 7        # solo esos reportes (id interno)
"""

from __future__ import annotations

import sys

from geoportal.compartido.infrastructure.db import abrir_pool, cerrar_pool, conexion
from geoportal.contenedor import construir


def main(ids: list[int]) -> int:
    abrir_pool()
    try:
        s = construir()
        with conexion() as conn:
            filas = conn.execute(
                "SELECT id, flight_id, project_id FROM rag.report WHERE status = 'READY' "
                + ("AND id = ANY(%s) " if ids else "") + "ORDER BY id",
                (ids,) if ids else None).fetchall()
        for f in filas:
            print(f"Indexando reporte {f['id']} (vuelo {f['flight_id']})…", flush=True)
            s.indexar(f["id"], f["flight_id"], f["project_id"])
        with conexion() as conn:
            for f in conn.execute("SELECT id, index_status, fragment_count, index_error "
                                  "FROM rag.report ORDER BY id").fetchall():
                print(f"  reporte {f['id']}: {f['index_status']} ({f['fragment_count']} fragmentos)"
                      + (f" — {f['index_error']}" if f["index_error"] else ""))
        s.tareas.cerrar()
        return 0
    finally:
        cerrar_pool()


if __name__ == "__main__":
    sys.exit(main([int(a) for a in sys.argv[1:]]))
