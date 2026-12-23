"""Embeddings and answer writing with the local Ollama models."""

from __future__ import annotations

import json

from geoportal.knowledge.domain.model.fragments import Fragment
from geoportal.shared.application.exceptions import ModelUnavailable
from geoportal.shared.infrastructure.ollama import Ollama


class OllamaEmbeddings:
    def __init__(self, ollama: Ollama, dimension: int) -> None:
        self._ollama = ollama
        self._dimension = dimension

    def _check(self, vectors: list[list[float]]) -> list[list[float]]:
        for v in vectors:
            if len(v) != self._dimension:
                raise ValueError(f"the embedding model returned {len(v)} dimensions and the "
                                 f"index expects {self._dimension} (APP_RAG_DIMENSION)")
        return vectors

    def of_documents(self, fragments: list[Fragment]) -> list[list[float]]:
        return self._check(self._ollama.embeddings(
            [f"title: {f.title} | text: {f.text}" for f in fragments]))

    def of_query(self, question: str) -> list[float]:
        return self._check(self._ollama.embeddings(
            [f"task: question answering | query: {question}"], timeout=30))[0]


class OllamaAnswerWriter:
    def __init__(self, ollama: Ollama) -> None:
        self._ollama = ollama

    def write(self, system: str, user: str) -> str:
        return self._ollama.chat(system, user, temperature=0.1, max_tokens=500)


class OllamaAnswerJudge:
    """A second reading by the model, with a verdict of fixed shape."""

    _VERDICT = {"type": "object",
                "properties": {"reason": {"type": "string"}, "stated": {"type": "boolean"}},
                "required": ["reason", "stated"]}

    def __init__(self, ollama: Ollama) -> None:
        self._ollama = ollama

    def objection(self, system: str, user: str) -> str | None:
        raw = self._ollama.chat(system, user, temperature=0.0, max_tokens=400,
                                schema=self._VERDICT)
        try:
            verdict = json.loads(raw)
            return None if verdict["stated"] is True else str(verdict["reason"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ModelUnavailable(f"unreadable verdict of the judge: {exc}") from exc
