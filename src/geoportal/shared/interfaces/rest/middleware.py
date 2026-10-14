"""ASGI middlewares: language, security headers, per-IP quotas and upload slots.

They are written as plain ASGI (and not with `BaseHTTPMiddleware`) so they do
not interfere with the SSE stream of the chat: the response has to go out token
by token, with no intermediate layer buffering it.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from geoportal.shared.infrastructure.i18n import (
    resolve_language,
    restore_language,
    translate,
    use_language,
)

from .responses import client_ip, error_body

log = logging.getLogger(__name__)

#: The API serves no HTML, scripts or styles: it can deny everything.
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"

#: FastAPI's Swagger UI loads its assets from jsDelivr. Only for /docs.
DOCS_CSP = (
    "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
    "style-src 'self' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; "
    "form-action 'self'; frame-ancestors 'none'"
)

_FIXED_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"geolocation=(), camera=(), microphone=(), payment=(), usb=()"),
    # HSTS only has an effect over HTTPS; TLS is terminated by the edge proxy.
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
]


def _headers(scope: Scope) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}


class LanguageMiddleware:
    """Resolves the language of the request from `Accept-Language` (English by
    default) and announces it back with `Content-Language`."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        language = resolve_language(_headers(scope).get("accept-language"))
        token = use_language(language)

        async def send_with_language(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"content-language", language.encode()))
                headers.append((b"vary", b"Accept-Language"))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_language)
        finally:
            restore_language(token)


class SecurityHeaders:
    """Security headers on EVERY backend response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        docs = path.startswith("/docs") or path.startswith("/redoc")
        csp = (DOCS_CSP if docs else API_CSP).encode()

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(_FIXED_HEADERS)
                headers.append((b"content-security-policy", csp))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


class _Bucket:
    """Token bucket with continuous refill («greedy», like Bucket4j)."""

    __slots__ = ("capacity", "per_second", "tokens", "last")

    def __init__(self, capacity: int, period: float) -> None:
        self.capacity = capacity
        self.per_second = capacity / period
        self.tokens = float(capacity)
        self.last = time.monotonic()

    def consume(self) -> bool:
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.per_second)
        self.last = now
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False


class ClientQuota:
    """In-memory buckets, one per IP, with a memory bound.

    No Redis: there is a single instance, and an approximate quota actually
    enforced is worth more than an exact one that adds a service to the
    deployment. Above `max_clients` the tracking restarts: a one-off amnesty,
    better than the counter itself becoming a memory exhaustion vector.
    """

    def __init__(self, capacity: int, period: float, max_clients: int) -> None:
        self.capacity = capacity
        self.period = period
        self.max_clients = max_clients
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def consume(self, client: str) -> bool:
        with self._lock:
            if len(self._buckets) > self.max_clients:
                log.warning("More than %d tracked clients; the counter restarts", self.max_clients)
                self._buckets.clear()
            bucket = self._buckets.get(client)
            if bucket is None:
                bucket = self._buckets[client] = _Bucket(self.capacity, self.period)
            return bucket.consume()


async def _respond(send: Send, status: int, message_code: str, retry_after: int | None = None) -> None:
    body = json.dumps(error_body(status, translate(message_code)), ensure_ascii=False).encode("utf-8")
    headers = [(b"content-type", b"application/json; charset=utf-8"),
               (b"content-length", str(len(body)).encode())]
    if retry_after is not None:
        headers.append((b"retry-after", str(retry_after).encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _client(scope: Scope) -> str:
    remote = scope.get("client")
    return client_ip(_headers(scope), remote[0] if remote else None)


class RequestRateLimit:
    """General per-IP quota over `/api/`. Health probes stay out."""

    def __init__(self, app: ASGIApp, *, enabled: bool, quota: ClientQuota) -> None:
        self.app = app
        self.enabled = enabled
        self.quota = quota

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] != "http" or not self.enabled
                or not scope.get("path", "").startswith("/api/")):
            await self.app(scope, receive, send)
            return
        client = _client(scope)
        if self.quota.consume(client):
            await self.app(scope, receive, send)
            return
        log.warning("Quota exhausted for %s on %s", client, scope.get("path"))
        await _respond(send, 429, "error.rate-limit", int(self.quota.period))


#: Upload routes: they cost hundreds of MB of traffic, disk and ingestion, so
#: they do not share the budget of a pixel query.
UPLOAD_ROUTES = re.compile(
    r"^/api/v1/projects/\d+/(uploads|reports/previews|flights/\d+/report)$")


class UploadLimit:
    """Per-IP upload quota + simultaneous ingestion slots + body size cap."""

    def __init__(self, app: ASGIApp, *, enabled: bool, quota: ClientQuota,
                 concurrent: int, max_size: Callable[[str], int], general_max_size: int) -> None:
        self.app = app
        self.enabled = enabled
        self.quota = quota
        self.slots = threading.BoundedSemaphore(concurrent)
        self.max_size = max_size
        self.general_max_size = general_max_size

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        is_upload = scope.get("method") == "POST" and UPLOAD_ROUTES.match(path) is not None
        limit = self.max_size(path) if is_upload else self.general_max_size

        # First size barrier: the declared length. It is rejected BEFORE reading
        # the body, with a readable 413 instead of a dropped connection.
        declared = _headers(scope).get("content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            await _respond(send, 413, "error.file-too-large")
            return

        if not is_upload:
            await self.app(scope, receive, send)
            return

        client = _client(scope)
        if self.enabled and not self.quota.consume(client):
            log.warning("Upload quota exhausted for %s", client)
            await _respond(send, 429, "error.upload-rate-limit", int(self.quota.period))
            return

        if not self.slots.acquire(blocking=False):
            log.warning("No simultaneous upload slot; the request from %s is rejected", client)
            await _respond(send, 429, "error.upload-busy", 30)
            return

        # Second barrier: what is REALLY received. Content-Length is written by
        # the sender; a chunked request does not declare it.
        received = 0
        exceeded = False

        async def receive_counting() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    raise _BodyTooLarge
            return message

        async def send_unless_exceeded(message: Message) -> None:
            # FastAPI turns any failure while reading the multipart into a
            # generic 400; that response is dropped and the readable 413 is sent.
            if not exceeded:
                await send(message)

        try:
            await self.app(scope, receive_counting, send_unless_exceeded)
        except _BodyTooLarge:
            pass
        finally:
            self.slots.release()
        if exceeded:
            await _respond(send, 413, "error.file-too-large")


class _BodyTooLarge(Exception):
    pass
