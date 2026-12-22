"""The Viewer of the current request, like the language: one per request."""

from __future__ import annotations

from contextvars import ContextVar, Token

from geoportal.shared.domain.viewer import Viewer

_current: ContextVar[Viewer | None] = ContextVar("viewer", default=None)


def current_viewer() -> Viewer | None:
    return _current.get()


def use_viewer(viewer: Viewer | None) -> Token:
    return _current.set(viewer)


def restore_viewer(token: Token) -> None:
    _current.reset(token)
