"""Chat sessions and messages (`rag.chat_sessions`, `rag.chat_messages`)."""

from __future__ import annotations

import json
import logging
from typing import Any

from geoportal.shared.infrastructure.database import Connections

log = logging.getLogger(__name__)


class SqlConversations:
    """Implements `Conversations`."""

    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def ensure_session(self, project_id: int, flight_id: int, session_id: int | None) -> int:
        with self._connection() as conn:
            if session_id is not None:
                row = conn.execute("SELECT id FROM rag.chat_sessions WHERE id = %s AND flight_id = %s",
                                   (session_id, flight_id)).fetchone()
                if row is not None:
                    return row["id"]
                log.info("Session %s does not belong to flight %s; a new one is opened",
                         session_id, flight_id)
            return conn.execute("INSERT INTO rag.chat_sessions (project_id, flight_id) "
                                "VALUES (%s, %s) RETURNING id",
                                (project_id, flight_id)).fetchone()["id"]

    def history(self, session_id: int, turns: int) -> list[tuple[str, str]]:
        with self._connection() as conn:
            rows = conn.execute("SELECT role, content FROM rag.chat_messages WHERE session_id = %s "
                                "ORDER BY id DESC LIMIT %s", (session_id, turns * 2)).fetchall()
        pairs: list[tuple[str, str]] = []
        pending: str | None = None
        for r in reversed(rows):
            if r["role"] == "user":
                pending = r["content"]
            elif pending is not None:
                pairs.append((pending, r["content"]))
                pending = None
        return pairs[-turns:]

    def record(self, session_id: int, role: str, content: str, *,
               source_type: str | None = None, latency_ms: int | None = None,
               sources: list[dict[str, Any]] | None = None) -> None:
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO rag.chat_messages (session_id, role, content, source_type, latency_ms, "
                "sources) VALUES (%s, %s, %s, %s, %s, %s::jsonb)",
                (session_id, role, content, source_type, latency_ms,
                 json.dumps(sources, ensure_ascii=False, default=str) if sources is not None
                 else None))
