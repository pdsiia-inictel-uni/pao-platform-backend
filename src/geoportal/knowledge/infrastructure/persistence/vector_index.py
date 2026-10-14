"""pgvector index over `rag.fragments` (HNSW, cosine distance)."""

from __future__ import annotations

import json

from geoportal.knowledge.application.outbound_services import Hit
from geoportal.knowledge.domain.model.fragments import Fragment, FragmentKind
from geoportal.shared.infrastructure.database import Connections


def _vector(values: list[float]) -> str:
    """pgvector literal. It is passed as text and cast with ::vector, without
    depending on the type adapter being registered in the connection."""
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


class PgVectorIndex:
    """Implements `VectorIndex`."""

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
                INSERT INTO rag.fragments (report_id, flight_id, project_id, kind, position, page,
                                           image_index, content, metadata, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::vector)
                """,
                [(report_id, flight_id, project_id, f.kind, f.position, f.page, f.image_index,
                  f"{f.title}\n{f.text}" if f.kind != FragmentKind.PAGE else f.text,
                  json.dumps({**f.metadata, "title": f.title}, ensure_ascii=False, default=str),
                  _vector(v)) for f, v in zip(fragments, vectors)])

    def search(self, flight_id: int, vector: list[float], k: int) -> list[Hit]:
        """Always filtered by flight: no search can return fragments of another
        report, nor of another project."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT id, kind, page, image_index, content, metadata,
                       embedding <=> %s::vector AS distance
                  FROM rag.fragments
                 WHERE flight_id = %s
                 ORDER BY embedding <=> %s::vector
                 LIMIT %s
                """, (_vector(vector), flight_id, _vector(vector), k)).fetchall()
        return [Hit(r["id"], r["kind"], r["metadata"].get("title", r["kind"]), r["content"],
                    r["page"], r["image_index"], r["metadata"], float(r["distance"]))
                for r in rows]
