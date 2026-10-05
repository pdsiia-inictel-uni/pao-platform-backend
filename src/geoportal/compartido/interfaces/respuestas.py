"""Contrato de error de la API: `{timestamp, status, error, message, details[]}`.

Es el mismo del backend Java: el `ToastService` del frontend ya sabe
interpretarlo, así que conservarlo permite conservar también su manejo de
errores.
"""

from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
from typing import Any

from fastapi.responses import JSONResponse


def cuerpo_error(estado: int, mensaje: str, detalles: list[str] | None = None) -> dict[str, Any]:
    cuerpo: dict[str, Any] = {
        "timestamp": datetime.now().isoformat(),
        "status": estado,
        "error": HTTPStatus(estado).phrase,
        "message": mensaje,
    }
    if detalles:
        cuerpo["details"] = detalles
    return cuerpo


def respuesta_error(estado: int, mensaje: str, detalles: list[str] | None = None,
                    cabeceras: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(cuerpo_error(estado, mensaje, detalles), status_code=estado,
                        headers=cabeceras)


def ip_cliente(cabeceras: dict[str, str] | Any, remoto: str | None) -> str:
    """Identifica al cliente detrás del proxy.

    `X-Forwarded-For` solo es de fiar porque, en despliegue, el único camino
    hasta esta aplicación pasa por el Nginx que la reescribe. Si el proceso se
    publicara directamente, la cabecera sería falsificable y las cuotas por IP,
    eludibles: el aislamiento de red es una premisa de este control.
    """
    reenviada = cabeceras.get("x-forwarded-for") if cabeceras else None
    if reenviada and reenviada.strip():
        return reenviada.split(",")[0].strip()
    return remoto or "desconocido"
