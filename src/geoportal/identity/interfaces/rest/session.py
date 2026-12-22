"""The session travels in an HttpOnly cookie, and every request resolves it."""

from __future__ import annotations

import logging
from collections.abc import Callable
from http.cookies import SimpleCookie

import anyio
from fastapi import Depends, Request, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from geoportal.identity.domain.exceptions import (
    AdministratorOnly,
    PasswordChangeRequired,
    SignInRequired,
)
from geoportal.shared.domain.viewer import Viewer
from geoportal.shared.infrastructure.viewer_context import (
    current_viewer,
    restore_viewer,
    use_viewer,
)

log = logging.getLogger(__name__)

COOKIE = "geoportal_session"
#: Only the API needs it: the cookie never travels with a map tile.
COOKIE_PATH = "/api"
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _cookie_token(scope: Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name == b"cookie":
            jar: SimpleCookie = SimpleCookie()
            try:
                jar.load(value.decode("latin-1"))
            except Exception:  # noqa: BLE001 — a malformed cookie is no session
                return None
            morsel = jar.get(COOKIE)
            return morsel.value if morsel else None
    return None


def _origin(scope: Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name == b"origin":
            return value.decode("latin-1")
    return None


class SessionMiddleware:
    """Resolves the cookie into a Viewer for the whole request."""

    def __init__(self, app: ASGIApp, *, resolve: Callable[[str], Viewer | None],
                 allowed_origins: list[str]) -> None:
        self.app = app
        self.resolve = resolve
        self.allowed = {o.rstrip("/") for o in allowed_origins}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        viewer = None
        token = _cookie_token(scope)
        if token:
            origin = _origin(scope)
            if scope.get("method") in _UNSAFE and origin and origin.rstrip("/") not in self.allowed:
                log.warning("Change from a foreign origin %s ignored as anonymous", origin)
            else:
                viewer = await anyio.to_thread.run_sync(self.resolve, token)
        context = use_viewer(viewer)
        try:
            await self.app(scope, receive, send)
        finally:
            restore_viewer(context)


def session_token(request: Request) -> str | None:
    return request.cookies.get(COOKIE)


def set_session_cookie(response: Response, token: str, max_age: int, secure: bool) -> None:
    response.set_cookie(COOKIE, token, max_age=max_age, path=COOKIE_PATH, httponly=True,
                        secure=secure, samesite="lax")


def clear_session_cookie(response: Response, secure: bool) -> None:
    response.delete_cookie(COOKIE, path=COOKIE_PATH, httponly=True, secure=secure,
                           samesite="lax")


# --- dependencies for the routes ----------------------------------------------------
def signed_in() -> Viewer:
    """Any signed-in user, even with a temporary password (to change it)."""
    viewer = current_viewer()
    if viewer is None:
        raise SignInRequired()
    return viewer


def ready(viewer: Viewer = Depends(signed_in)) -> Viewer:
    """A signed-in user who already replaced their temporary password."""
    if not viewer.ready:
        raise PasswordChangeRequired()
    return viewer


def administrator(viewer: Viewer = Depends(ready)) -> Viewer:
    if not viewer.is_admin:
        raise AdministratorOnly()
    return viewer
