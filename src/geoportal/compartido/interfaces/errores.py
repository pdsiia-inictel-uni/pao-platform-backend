"""Traducción de excepciones a respuestas HTTP.

Criterio: los mensajes de 4xx son útiles para quien usa mal la API y se
entregan tal cual; los de 5xx son genéricos y el detalle se queda en el log.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from geoportal.compartido.application.excepciones import ServicioNoDisponible
from geoportal.compartido.domain.excepciones import (
    Conflicto,
    CuotaAgotada,
    DatoDeDominioInvalido,
    EntradaRechazada,
    PeticionInvalida,
    RecursoNoEncontrado,
)

from .respuestas import respuesta_error

log = logging.getLogger(__name__)

_MENSAJES_HTTP = {404: "Recurso no encontrado", 405: "Método no admitido en esta ruta",
                  413: "El archivo supera el tamaño máximo permitido"}


def _detalle_de_validacion(error: dict) -> str:
    campo = ".".join(str(p) for p in error.get("loc", ())[1:]) or "petición"
    tipo = error.get("type", "")
    if tipo == "missing":
        return f"Falta el parámetro obligatorio '{campo}'"
    if tipo in ("float_parsing", "int_parsing", "float_type", "int_type"):
        return f"El parámetro '{campo}' no tiene un valor numérico válido"
    return f"{campo}: {error.get('msg', 'valor no válido')}"


def registrar(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validacion(_: Request, exc: RequestValidationError):
        return respuesta_error(400, "Parámetros inválidos",
                               [_detalle_de_validacion(e) for e in exc.errors()])

    @app.exception_handler(DatoDeDominioInvalido)
    @app.exception_handler(PeticionInvalida)
    async def _invalido(_: Request, exc):
        return respuesta_error(400, exc.mensaje)

    @app.exception_handler(RecursoNoEncontrado)
    async def _no_encontrado(_: Request, exc: RecursoNoEncontrado):
        return respuesta_error(404, exc.mensaje)

    @app.exception_handler(Conflicto)
    async def _conflicto(_: Request, exc: Conflicto):
        return respuesta_error(409, exc.mensaje)

    @app.exception_handler(EntradaRechazada)
    async def _rechazada(_: Request, exc: EntradaRechazada):
        return respuesta_error(422, exc.mensaje)

    @app.exception_handler(CuotaAgotada)
    async def _cuota(_: Request, exc: CuotaAgotada):
        return respuesta_error(429, exc.mensaje)

    @app.exception_handler(ServicioNoDisponible)
    async def _no_disponible(_: Request, exc: ServicioNoDisponible):
        log.error("%s: %s", type(exc).__name__, exc.detalle)
        return respuesta_error(503, exc.mensaje_publico)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        mensaje = _MENSAJES_HTTP.get(exc.status_code) or (
            exc.detail if isinstance(exc.detail, str) else "Petición no válida")
        return respuesta_error(exc.status_code, mensaje)

    @app.exception_handler(Exception)
    async def _inesperado(_: Request, exc: Exception):
        log.error("Error no controlado: %s", exc, exc_info=exc)
        return respuesta_error(500, "Error interno del servidor")
