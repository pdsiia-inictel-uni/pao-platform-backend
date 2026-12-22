"""Indexes again the registered reports (semantic search).

Only the ones registered from Telepalma: the others keep the index they have."""

from __future__ import annotations

import sys

from geoportal.container import build
from geoportal.shared.infrastructure.database import close_pool, connection, open_pool


def main(ids: list[int]) -> int:
    open_pool()
    try:
        s = build()
        with connection() as conn:
            rows = conn.execute(
                "SELECT id, flight_id, project_id FROM rag.reports "
                "WHERE template_version LIKE 'telepalma-%%' "
                + ("AND id = ANY(%s) " if ids else "") + "ORDER BY id",
                (ids,) if ids else None).fetchall()
        for r in rows:
            print(f"Indexing report {r['id']} (flight {r['flight_id']})…", flush=True)
            s.indexer(r["id"], r["flight_id"], r["project_id"])
        with connection() as conn:
            for r in conn.execute("SELECT id, index_status, fragment_count, index_error "
                                  "FROM rag.reports ORDER BY id").fetchall():
                print(f"  report {r['id']}: {r['index_status']} ({r['fragment_count']} fragments)"
                      + (f" — {r['index_error']}" if r["index_error"] else ""))
        s.tasks.close()
        return 0
    finally:
        close_pool()


if __name__ == "__main__":
    sys.exit(main([int(a) for a in sys.argv[1:]]))
