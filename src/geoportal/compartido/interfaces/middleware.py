"""Middlewares ASGI: cabeceras de seguridad, cuotas por IP y cupo de subidas.

Se escriben como ASGI puro (y no con `BaseHTTPMiddleware`) para no interferir
con el flujo SSE del chat: la respuesta tiene que salir token a token, sin que
ninguna capa intermedia la acumule.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .respuestas import cuerpo_error, ip_cliente

log = logging.getLogger(__name__)

#: La API no sirve HTML, scripts ni estilos: puede negarlo todo.
CSP_API = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"

#: Swagger UI de FastAPI carga sus recursos desde jsDelivr. Solo para /docs.
CSP_DOCUMENTACION = (
    "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
    "style-src 'self' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; "
    "form-action 'self'; frame-ancestors 'none'"
)

_CABECERAS_FIJAS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"geolocation=(), camera=(), microphone=(), payment=(), usb=()"),
    # HSTS solo surte efecto sobre HTTPS; el TLS lo termina el proxy de borde.
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
]


class CabecerasDeSeguridad:
    """Cabeceras de seguridad en TODAS las respuestas del backend."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        ruta: str = scope.get("path", "")
        documentacion = ruta.startswith("/docs") or ruta.startswith("/redoc")
        csp = (CSP_DOCUMENTACION if documentacion else CSP_API).encode()

        async def enviar(mensaje: Message) -> None:
            if mensaje["type"] == "http.response.start":
                cabeceras = list(mensaje.get("headers", []))
                cabeceras.extend(_CABECERAS_FIJAS)
                cabeceras.append((b"content-security-policy", csp))
                mensaje["headers"] = cabeceras
            await send(mensaje)

        await self.app(scope, receive, enviar)


class _Cubo:
    """Cubo de fichas con reposición continua («greedy», como Bucket4j)."""

    __slots__ = ("capacidad", "por_segundo", "fichas", "ultimo")

    def __init__(self, capacidad: int, periodo: float) -> None:
        self.capacidad = capacidad
        self.por_segundo = capacidad / periodo
        self.fichas = float(capacidad)
        self.ultimo = time.monotonic()

    def consumir(self) -> bool:
        ahora = time.monotonic()
        self.fichas = min(self.capacidad, self.fichas + (ahora - self.ultimo) * self.por_segundo)
        self.ultimo = ahora
        if self.fichas >= 1:
            self.fichas -= 1
            return True
        return False


class CuotaPorCliente:
    """Cubos en memoria, uno por IP, con cota de memoria.

    Sin Redis: hay una sola instancia y una cuota aproximada aplicada de verdad
    vale más que una exacta que añada un servicio al despliegue. Al superar
    `max_clientes` se reinicia el seguimiento: es una amnistía puntual,
    preferible a que el propio contador sea un vector de agotamiento de memoria.
    """

    def __init__(self, capacidad: int, periodo: float, max_clientes: int) -> None:
        self.capacidad = capacidad
        self.periodo = periodo
        self.max_clientes = max_clientes
        self._cubos: dict[str, _Cubo] = {}
        self._cerrojo = threading.Lock()

    def consumir(self, cliente: str) -> bool:
        with self._cerrojo:
            if len(self._cubos) > self.max_clientes:
                log.warning("Se superaron %d clientes rastreados; se reinicia el contador",
                            self.max_clientes)
                self._cubos.clear()
            cubo = self._cubos.get(cliente)
            if cubo is None:
                cubo = self._cubos[cliente] = _Cubo(self.capacidad, self.periodo)
            return cubo.consumir()


async def _responder(send: Send, estado: int, mensaje: str, reintentar_en: int | None = None) -> None:
    cuerpo = json.dumps(cuerpo_error(estado, mensaje), ensure_ascii=False).encode("utf-8")
    cabeceras = [(b"content-type", b"application/json; charset=utf-8"),
                 (b"content-length", str(len(cuerpo)).encode())]
    if reintentar_en is not None:
        cabeceras.append((b"retry-after", str(reintentar_en).encode()))
    await send({"type": "http.response.start", "status": estado, "headers": cabeceras})
    await send({"type": "http.response.body", "body": cuerpo})


def _cabeceras(scope: Scope) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}


def _cliente(scope: Scope) -> str:
    remoto = scope.get("client")
    return ip_cliente(_cabeceras(scope), remoto[0] if remoto else None)


class LimiteDePeticiones:
    """Cuota general por IP sobre `/api/`. Las sondas de salud quedan fuera."""

    def __init__(self, app: ASGIApp, *, habilitado: bool, cuota: CuotaPorCliente) -> None:
        self.app = app
        self.habilitado = habilitado
        self.cuota = cuota

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] != "http" or not self.habilitado
                or not scope.get("path", "").startswith("/api/")):
            await self.app(scope, receive, send)
            return
        cliente = _cliente(scope)
        if self.cuota.consumir(cliente):
            await self.app(scope, receive, send)
            return
        log.warning("Cuota agotada para %s en %s", cliente, scope.get("path"))
        await _responder(send, 429,
                         "Ha superado el límite de consultas. Intente nuevamente en unos momentos.",
                         int(self.cuota.periodo))


#: Rutas de subida: cuestan cientos de MB de tránsito, disco e ingestión, así que
#: no comparten presupuesto con una consulta de píxel.
RUTAS_DE_SUBIDA = re.compile(
    r"^/api/v1/proyectos/\d+/(carga|reportes/previsualizacion|vuelos/\d+/reporte)$")


class LimiteDeSubidas:
    """Cuota de subidas por IP + cupo de ingestiones simultáneas + tope de cuerpo."""

    def __init__(self, app: ASGIApp, *, habilitado: bool, cuota: CuotaPorCliente,
                 concurrentes: int, tamano_maximo: Callable[[str], int],
                 tamano_maximo_general: int) -> None:
        self.app = app
        self.habilitado = habilitado
        self.cuota = cuota
        self.cupo = threading.BoundedSemaphore(concurrentes)
        self.tamano_maximo = tamano_maximo
        self.tamano_maximo_general = tamano_maximo_general

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        ruta: str = scope.get("path", "")
        es_subida = scope.get("method") == "POST" and RUTAS_DE_SUBIDA.match(ruta) is not None
        limite = self.tamano_maximo(ruta) if es_subida else self.tamano_maximo_general

        # Primera barrera de tamaño: la longitud declarada. Se rechaza ANTES de
        # leer el cuerpo, con un 413 en español en lugar de un corte de conexión.
        declarada = _cabeceras(scope).get("content-length")
        if declarada and declarada.isdigit() and int(declarada) > limite:
            await _responder(send, 413, "El archivo supera el tamaño máximo permitido")
            return

        if not es_subida:
            await self.app(scope, receive, send)
            return

        cliente = _cliente(scope)
        if self.habilitado and not self.cuota.consumir(cliente):
            log.warning("Cuota de subidas agotada para %s", cliente)
            await _responder(send, 429, "Ha realizado demasiadas subidas seguidas. Espere unos "
                                        "minutos antes de volver a intentarlo.",
                             int(self.cuota.periodo))
            return

        if not self.cupo.acquire(blocking=False):
            log.warning("Sin cupo de subidas simultáneas; se rechaza la petición de %s", cliente)
            await _responder(send, 429, "El servidor está procesando otras cargas en este momento. "
                                        "Inténtelo de nuevo en unos instantes.", 30)
            return

        # Segunda barrera: lo REALMENTE recibido. Content-Length lo escribe
        # quien envía; una petición chunked no lo declara.
        recibidos = 0
        excedido = False

        async def recibir() -> Message:
            nonlocal recibidos, excedido
            mensaje = await receive()
            if mensaje["type"] == "http.request":
                recibidos += len(mensaje.get("body", b""))
                if recibidos > limite:
                    excedido = True
                    raise _CuerpoDemasiadoGrande
            return mensaje

        async def enviar(mensaje: Message) -> None:
            # FastAPI convierte cualquier fallo al leer el multipart en un 400
            # genérico; esa respuesta se descarta y se envía el 413 legible.
            if not excedido:
                await send(mensaje)

        try:
            await self.app(scope, recibir, enviar)
        except _CuerpoDemasiadoGrande:
            pass
        finally:
            self.cupo.release()
        if excedido:
            await _responder(send, 413, "El archivo supera el tamaño máximo permitido")


class _CuerpoDemasiadoGrande(Exception):
    pass


def ahora_iso() -> str:
    return datetime.now().isoformat()
