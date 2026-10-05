"""Chat sobre el PDF de un vuelo, por Server-Sent Events.

Eventos: `session` · `sources` · `token` · `result` · `done` · `error`.
El texto que llega por `token` es provisional; el autoritativo es el de
`result`, que dice además si superó la verificación de cifras.
"""

from __future__ import annotations

import json
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from geoportal.contenedor import Servicios, servicios

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/proyectos/{proyecto_id}/vuelos/{vuelo_id}",
                   tags=["Chat sobre el PDF"])


class Pregunta(BaseModel):
    pregunta: str = Field(..., min_length=1, max_length=2000)
    sesionId: int | None = Field(default=None, ge=1)


def _evento(nombre: str, datos: dict) -> bytes:
    return f"event: {nombre}\ndata: {json.dumps(datos, ensure_ascii=False, default=str)}\n\n".encode()


@router.post("/chat", summary="Pregunta sobre el reporte PDF del vuelo (SSE)",
             description="Solo disponible cuando el PDF está confirmado, extraído e indexado; si no, "
                         "responde 409 con el motivo.")
def chat(proyecto_id: Annotated[int, Path(ge=1)], vuelo_id: Annotated[int, Path(ge=1)],
         peticion: Pregunta, s: Servicios = Depends(servicios)):
    if not peticion.pregunta.strip():
        from geoportal.compartido.domain.excepciones import PeticionInvalida
        raise PeticionInvalida("La pregunta no puede estar vacía.")
    sesion, codigo = s.conversar.preparar(proyecto_id, vuelo_id, peticion.pregunta,
                                          peticion.sesionId)

    def flujo():
        try:
            for nombre, datos in s.conversar.conversar(vuelo_id, codigo, peticion.pregunta, sesion):
                yield _evento(nombre, datos)
        except Exception:  # noqa: BLE001 — empezado el flujo, el fallo solo puede ir como evento
            log.exception("Se interrumpió la conversación del vuelo %s", vuelo_id)
            yield _evento("error", {"message": "no se pudo completar la respuesta"})

    return StreamingResponse(flujo(), media_type="text/event-stream", headers={
        # Sin esto, un proxy intermedio acumula la respuesta y el efecto token a
        # token desaparece.
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
