"""Ollama client: generation (streaming or not) and embeddings.

A single client for both local models: `gemma4:e2b` writes and `embeddinggemma`
turns text into vectors for the semantic search.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from typing import Any

import httpx

from geoportal.shared.application.exceptions import ModelUnavailable

log = logging.getLogger(__name__)

#: Some models prepend their reasoning even when asked not to think.
_THINKING = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def without_thinking(text: str) -> str:
    return _THINKING.sub("", text or "").strip()


class Ollama:
    def __init__(self, url: str, model: str, embedding_model: str, timeout: float) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self.embedding_model = embedding_model
        self.timeout = timeout

    def _body(self, messages: list[dict[str, str]], temperature: float, max_tokens: int,
              stream: bool) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            # Writing from given data does not need to reason out loud: it would
            # be seconds of latency and text the user would see first.
            "think": False,
            # Low temperature: it is not a creative task.
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }

    def chat(self, messages: list[dict[str, str]], *, temperature: float = 0.2,
             max_tokens: int = 500, timeout: float | None = None) -> str:
        try:
            response = httpx.post(f"{self.url}/api/chat",
                                  json=self._body(messages, temperature, max_tokens, False),
                                  timeout=timeout or self.timeout)
            response.raise_for_status()
            return without_thinking(response.json()["message"]["content"])
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ModelUnavailable(f"Ollama did not answer the chat: {exc}") from exc

    def stream_chat(self, messages: list[dict[str, str]], *, temperature: float = 0.2,
                    max_tokens: int = 600) -> Iterator[str]:
        """Yields the pieces as they arrive. Raises `ModelUnavailable` if Ollama
        does not answer: the caller decides the fallback answer."""
        try:
            with httpx.stream("POST", f"{self.url}/api/chat",
                              json=self._body(messages, temperature, max_tokens, True),
                              timeout=self.timeout) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    piece = chunk.get("message", {}).get("content", "")
                    if piece:
                        yield piece
                    if chunk.get("done"):
                        break
        except httpx.HTTPError as exc:
            raise ModelUnavailable(f"Ollama did not answer the chat: {exc}") from exc

    def embeddings(self, texts: list[str], *, timeout: float = 120.0) -> list[list[float]]:
        if not texts:
            return []
        try:
            response = httpx.post(f"{self.url}/api/embed",
                                  json={"model": self.embedding_model, "input": texts},
                                  timeout=timeout)
            response.raise_for_status()
            vectors = response.json()["embeddings"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ModelUnavailable(f"Ollama returned no embeddings: {exc}") from exc
        if len(vectors) != len(texts):
            raise ModelUnavailable("Ollama returned a different number of embeddings than requested")
        return vectors

    def reachable(self, timeout: float = 2.0) -> bool:
        try:
            return httpx.get(f"{self.url}/api/tags", timeout=timeout).status_code == 200
        except httpx.HTTPError:
            return False
