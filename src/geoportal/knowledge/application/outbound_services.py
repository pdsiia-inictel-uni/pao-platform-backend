"""Ports of the semantic search."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any, Protocol

from geoportal.knowledge.domain.model.fragments import Fragment, ReportToIndex
from geoportal.knowledge.domain.verification import ReportFigures


class ReportSource(Protocol):
    def load(self, report_id: int) -> ReportToIndex: ...

    def mark_index(self, report_id: int, status: str, error: str | None = None,
                   fragments: int | None = None) -> None: ...


class ReportFacts(Protocol):
    def figures(self, flight_id: int) -> ReportFigures:
        """The registered counts: the reference to check what an answer claims."""


class Embeddings(Protocol):
    def of_documents(self, fragments: list[Fragment]) -> list[list[float]]: ...

    def of_query(self, question: str) -> list[float]: ...


@dataclass(frozen=True)
class Hit:
    """A retrieved fragment and its cosine distance to the question (0 = identical)."""

    id: int
    kind: str
    title: str
    text: str
    image_index: int | None
    metadata: dict[str, Any] = field(default_factory=dict)
    distance: float = 1.0


class VectorIndex(Protocol):
    def replace(self, report_id: int, flight_id: int, project_id: int,
                fragments: list[Fragment], vectors: list[list[float]]) -> None: ...

    def search(self, flight_id: int, vector: list[float], k: int) -> list[Hit]: ...

    def named(self, flight_id: int, vector: list[float], photos: Collection[int],
              files: Collection[str], *, species: bool) -> list[Hit]:
        """The fragments the question names, however little they resemble it: these photos, by
        number or by file name (lowercase), and the count by species."""


class AnswerWriter(Protocol):
    def write(self, system: str, user: str) -> str:
        """Raises `ModelUnavailable` if the model does not answer."""


class AnswerJudge(Protocol):
    def objection(self, system: str, user: str) -> str | None:
        """What the fragments do not support, or `None` if the answer is right.

        Raises `ModelUnavailable` if the model does not answer or its verdict is unreadable."""


class Conversations(Protocol):
    def ensure_session(self, project_id: int, flight_id: int, session_id: int | None) -> int:
        """A session NEVER spans two flights: the one of another flight is not reused."""

    def history(self, session_id: int, turns: int) -> list[tuple[str, str]]: ...

    def record(self, session_id: int, role: str, content: str, *,
               source_type: str | None = None, latency_ms: int | None = None,
               sources: list[dict[str, Any]] | None = None) -> None: ...
