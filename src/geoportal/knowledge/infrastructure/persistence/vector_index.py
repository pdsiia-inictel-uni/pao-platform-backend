"""pgvector index over `rag.fragments` (HNSW, cosine distance)."""

from __future__ import annotations

import json
from collections.abc import Collection
from typing import Any

from geoportal.knowledge.application.outbound_services import Hit
from geoportal.knowledge.domain.model.fragments import SPECIES_KEY, Fragment
from geoportal.shared.infrastructure.database import Connections


def _vector(values: list[float]) -> str:
    """pgvector literal."""
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


def _hit(r: dict[str, Any]) -> Hit:
    return Hit(r["id"], r["kind"], r["metadata"].get("title", r["kind"]), r["content"],
               r["image_index"], r["metadata"], float(r["distance"]))


class PgVectorIndex:
    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def replace(self, report_id: int, flight_id: int, project_id: int,
                fragments: list[Fragment], vectors: list[list[float]]) -> None:
        if len(fragments) != len(vectors):
            raise ValueError("there is a different number of fragments and vectors")
        with self._connection() as conn:
            conn.execute("DELETE FROM rag.fragments WHERE report_id = %s", (report_id,))
            conn.cursor().executemany(
                """
                INSERT INTO rag.fragments (report_id, flight_id, project_id, kind, position,
                                           image_index, content, metadata, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::vector)
                """,
                [(report_id, flight_id, project_id, f.kind, f.position, f.image_index,
                  f"{f.title}\n{f.text}",
                  json.dumps({**f.metadata, "title": f.title}, ensure_ascii=False, default=str),
                  _vector(v)) for f, v in zip(fragments, vectors, strict=True)])

    def search(self, flight_id: int, vector: list[float], k: int) -> list[Hit]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT id, kind, image_index, content, metadata,
                       embedding <=> %s::vector AS distance
                  FROM rag.fragments
                 WHERE flight_id = %s
                 ORDER BY embedding <=> %s::vector
                 LIMIT %s
                """, (_vector(vector), flight_id, _vector(vector), k)).fetchall()
        return [_hit(r) for r in rows]

    def named(self, flight_id: int, vector: list[float], photos: Collection[int],
              files: Collection[str], *, species: bool) -> list[Hit]:
        if not (photos or files or species):
            return []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT id, kind, image_index, content, metadata,
                       embedding <=> %s::vector AS distance
                  FROM rag.fragments
                 WHERE flight_id = %s
                   AND (image_index = ANY(%s) OR metadata->>'file' = ANY(%s)
                        OR metadata->>'key' = %s)
                 ORDER BY image_index NULLS LAST
                """, (_vector(vector), flight_id, list(photos), list(files),
                      SPECIES_KEY if species else None)).fetchall()
        return [_hit(r) for r in rows]
