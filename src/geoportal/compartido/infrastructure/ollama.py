"""Cliente de Ollama: generación (streaming o no) y embeddings.

Un solo cliente para los dos modelos locales: `gemma4:e2b` redacta y
`embeddinggemma` convierte texto en vectores para la búsqueda semántica.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from typing import Any

import httpx

from geoportal.compartido.application.excepciones import ModeloNoDisponible

log = logging.getLogger(__name__)

#: Algunos modelos anteponen su razonamiento aunque se les pida no pensar.
_PENSAMIENTO = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def sin_pensamiento(texto: str) -> str:
    return _PENSAMIENTO.sub("", texto or "").strip()


class Ollama:
    def __init__(self, url: str, modelo: str, modelo_embeddings: str, timeout: float) -> None:
        self.url = url.rstrip("/")
        self.modelo = modelo
        self.modelo_embeddings = modelo_embeddings
        self.timeout = timeout

    def _cuerpo(self, mensajes: list[dict[str, str]], temperatura: float, maximo: int,
                stream: bool) -> dict[str, Any]:
        return {
            "model": self.modelo,
            "messages": mensajes,
            "stream": stream,
            # Redactar a partir de datos dados no necesita razonar en voz alta:
            # serían segundos de latencia y texto que el usuario vería primero.
            "think": False,
            # Temperatura baja: no es una tarea creativa.
            "options": {"temperature": temperatura, "num_predict": maximo},
        }

    def chat(self, mensajes: list[dict[str, str]], *, temperatura: float = 0.2,
             maximo: int = 500, timeout: float | None = None) -> str:
        try:
            respuesta = httpx.post(f"{self.url}/api/chat",
                                   json=self._cuerpo(mensajes, temperatura, maximo, False),
                                   timeout=timeout or self.timeout)
            respuesta.raise_for_status()
            return sin_pensamiento(respuesta.json()["message"]["content"])
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ModeloNoDisponible(f"Ollama no respondió al chat: {exc}") from exc

    def chat_en_streaming(self, mensajes: list[dict[str, str]], *, temperatura: float = 0.2,
                          maximo: int = 600) -> Iterator[str]:
        """Entrega los fragmentos según llegan. Lanza `ModeloNoDisponible` si
        Ollama no responde: quien llama decide la respuesta de reserva."""
        try:
            with httpx.stream("POST", f"{self.url}/api/chat",
                              json=self._cuerpo(mensajes, temperatura, maximo, True),
                              timeout=self.timeout) as respuesta:
                respuesta.raise_for_status()
                for linea in respuesta.iter_lines():
                    if not linea:
                        continue
                    try:
                        trozo = json.loads(linea)
                    except json.JSONDecodeError:
                        continue
                    fragmento = trozo.get("message", {}).get("content", "")
                    if fragmento:
                        yield fragmento
                    if trozo.get("done"):
                        break
        except httpx.HTTPError as exc:
            raise ModeloNoDisponible(f"Ollama no respondió al chat: {exc}") from exc

    def embeddings(self, textos: list[str], *, timeout: float = 120.0) -> list[list[float]]:
        if not textos:
            return []
        try:
            respuesta = httpx.post(f"{self.url}/api/embed",
                                   json={"model": self.modelo_embeddings, "input": textos},
                                   timeout=timeout)
            respuesta.raise_for_status()
            vectores = respuesta.json()["embeddings"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ModeloNoDisponible(f"Ollama no devolvió embeddings: {exc}") from exc
        if len(vectores) != len(textos):
            raise ModeloNoDisponible("Ollama devolvió un número de embeddings distinto del pedido")
        return vectores

    def alcanzable(self, timeout: float = 2.0) -> bool:
        try:
            return httpx.get(f"{self.url}/api/tags", timeout=timeout).status_code == 200
        except httpx.HTTPError:
            return False
