"""Embeddings and answer writing with the local Ollama models."""

from __future__ import annotations

from collections.abc import Iterator

from geoportal.knowledge.domain.model.fragments import Fragment
from geoportal.shared.infrastructure.ollama import Ollama


class OllamaEmbeddings:
    """Implements `Embeddings` with embeddinggemma.

    That model is trained with different task prefixes for the question and for
    the document; using them improves retrieval noticeably.
    """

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
    """Implements `AnswerWriter`."""

    def __init__(self, ollama: Ollama) -> None:
        self._ollama = ollama

    def stream(self, system: str, user: str) -> Iterator[str]:
        return self._ollama.stream_chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.1, max_tokens=500)
