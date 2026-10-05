"""Caso de uso: indexar un reporte extraído para la búsqueda semántica."""

from __future__ import annotations

import logging
import time

from geoportal.contextos.conocimiento.application.puertos import (
    Embeddings,
    FuenteDeReportes,
    IndiceVectorial,
)
from geoportal.contextos.conocimiento.domain.fragmentos import fragmentar

log = logging.getLogger(__name__)

_LOTE = 32


class IndexarReporte:
    def __init__(self, fuente: FuenteDeReportes, embeddings: Embeddings,
                 indice: IndiceVectorial) -> None:
        self._fuente = fuente
        self._embeddings = embeddings
        self._indice = indice

    def __call__(self, report_id: int, flight_id: int, project_id: int) -> None:
        """No propaga: se ejecuta en segundo plano. Si falla, el reporte queda
        con el índice FAILED y el chat explica por qué no está disponible."""
        inicio = time.monotonic()
        try:
            self._fuente.marcar_indice(report_id, "INDEXING")
            fragmentos = fragmentar(self._fuente.cargar(report_id))
            vectores: list[list[float]] = []
            for i in range(0, len(fragmentos), _LOTE):
                vectores += self._embeddings.de_documentos(fragmentos[i:i + _LOTE])
            self._indice.reemplazar(report_id, flight_id, project_id, fragmentos, vectores)
            self._fuente.marcar_indice(report_id, "READY", fragmentos=len(fragmentos))
            log.info("Reporte %s indexado: %d fragmentos en %.1f s", report_id, len(fragmentos),
                     time.monotonic() - inicio)
        except Exception as exc:  # noqa: BLE001
            log.exception("No se pudo indexar el reporte %s", report_id)
            try:
                self._fuente.marcar_indice(report_id, "FAILED", f"{type(exc).__name__}: {exc}"[:1000])
            except Exception:  # noqa: BLE001
                log.exception("Además, no se pudo registrar el fallo de indexación")
