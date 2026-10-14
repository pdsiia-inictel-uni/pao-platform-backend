"""Writes every `Message` of a REST resource in the language of the request."""

from __future__ import annotations

from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from geoportal.shared.domain.messages import Message
from geoportal.shared.infrastructure.i18n import translate


def text_of(message: Message) -> str:
    params = {k: text_of(v) if isinstance(v, Message) else v for k, v in message.params.items()}
    return translate(message.code, **params)


def localize(value: Any) -> Any:
    """Recursively replaces each `Message` with its translated text."""
    if isinstance(value, Message):
        return text_of(value)
    if isinstance(value, dict):
        return {k: localize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [localize(v) for v in value]
    return value


def localized_json(value: Any, status_code: int = 200,
                   headers: dict[str, str] | None = None) -> JSONResponse:
    """JSON response with every message written in the language of the request."""
    return JSONResponse(jsonable_encoder(localize(value)), status_code=status_code, headers=headers)
