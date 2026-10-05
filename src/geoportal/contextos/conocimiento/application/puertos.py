"""Puertos de la búsqueda semántica."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from geoportal.contextos.conocimiento.domain.fragmentos import Fragmento, ReporteParaIndexar


class FuenteDeReportes(Protocol):
    def cargar(self, report_id: int) -> ReporteParaIndexar: ...

    def marcar_indice(self, report_id: int, estado: str, error: str | None = None,
                      fragmentos: int | None = None) -> None: ...


class Embeddings(Protocol):
    def de_documentos(self, fragmentos: list[Fragmento]) -> list[list[float]]: ...

    def de_consulta(self, pregunta: str) -> list[float]: ...


@dataclass(frozen=True)
class Acierto:
    """Un fragmento recuperado y su distancia coseno a la pregunta (0 = idéntico)."""

    id: int
    tipo: str
    titulo: str
    texto: str
    pagina: int | None
    image_index: int | None
    metadatos: dict[str, Any] = field(default_factory=dict)
    distancia: float = 1.0


class IndiceVectorial(Protocol):
    def reemplazar(self, report_id: int, flight_id: int, project_id: int,
                   fragmentos: list[Fragmento], vectores: list[list[float]]) -> None: ...

    def buscar(self, flight_id: int, vector: list[float], k: int) -> list[Acierto]: ...


class Redactor(Protocol):
    def en_streaming(self, sistema: str, usuario: str) -> Iterator[str]:
        """Lanza `ModeloNoDisponible` si el modelo no responde."""


class Conversaciones(Protocol):
    def asegurar_sesion(self, project_id: int, flight_id: int, session_id: int | None) -> int:
        """Una sesión NUNCA abarca dos vuelos: la de otro vuelo no se reutiliza."""

    def historial(self, session_id: int, turnos: int) -> list[tuple[str, str]]: ...

    def registrar(self, session_id: int, rol: str, contenido: str, *,
                  source_type: str | None = None, latency_ms: int | None = None,
                  sources: list[dict[str, Any]] | None = None) -> None: ...
