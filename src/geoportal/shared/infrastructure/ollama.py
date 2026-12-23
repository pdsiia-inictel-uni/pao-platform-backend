"""Ollama client: generation and embeddings."""

from __future__ import annotations

import re
from typing import Any

import httpx

from geoportal.shared.application.exceptions import ModelUnavailable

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

    def chat(self, system: str, user: str, *, temperature: float, max_tokens: int,
             schema: dict[str, Any] | None = None) -> str:
        """With `schema`, the answer is a JSON of that shape."""
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if schema:
            body["format"] = schema
        try:
            response = httpx.post(f"{self.url}/api/chat", json=body, timeout=self.timeout)
            response.raise_for_status()
            return without_thinking(response.json()["message"]["content"])
        except (httpx.HTTPError, KeyError, ValueError) as exc:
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
