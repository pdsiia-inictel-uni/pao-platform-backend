"""Translation of exceptions into HTTP responses."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from geoportal.shared.application.exceptions import ServiceUnavailable
from geoportal.shared.domain.exceptions import (
    Conflict,
    DomainError,
    Forbidden,
    InvalidDomainValue,
    InvalidRequest,
    QuotaExceeded,
    RejectedInput,
    ResourceNotFound,
    Unauthenticated,
)
from geoportal.shared.domain.messages import Message
from geoportal.shared.infrastructure.i18n import translate

from .localization import text_of
from .responses import error_response

log = logging.getLogger(__name__)

_HTTP_MESSAGES = {401: "auth.required", 403: "auth.forbidden", 404: "error.not-found",
                  405: "error.method-not-allowed",
                  413: "error.file-too-large"}


def message_of(error: DomainError) -> str:
    return text_of(Message(error.code, error.params))


def _validation_detail(error: dict) -> str:
    field = ".".join(str(p) for p in error.get("loc", ())[1:]) or "request"
    kind = error.get("type", "")
    if kind == "missing":
        return translate("validation.missing", field=field)
    if kind in ("float_parsing", "int_parsing", "float_type", "int_type"):
        return translate("validation.not-a-number", field=field)
    return f"{field}: {error.get('msg', translate('validation.invalid-value'))}"


def register(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return error_response(400, translate("validation.request-failed"),
                              [_validation_detail(e) for e in exc.errors()])

    @app.exception_handler(InvalidDomainValue)
    @app.exception_handler(InvalidRequest)
    async def _invalid(_: Request, exc: DomainError):
        return error_response(400, message_of(exc))

    @app.exception_handler(Unauthenticated)
    async def _unauthenticated(_: Request, exc: Unauthenticated):
        return error_response(401, message_of(exc))

    @app.exception_handler(Forbidden)
    async def _forbidden(_: Request, exc: Forbidden):
        return error_response(403, message_of(exc))

    @app.exception_handler(ResourceNotFound)
    async def _not_found(_: Request, exc: ResourceNotFound):
        return error_response(404, message_of(exc))

    @app.exception_handler(Conflict)
    async def _conflict(_: Request, exc: Conflict):
        return error_response(409, message_of(exc))

    @app.exception_handler(RejectedInput)
    async def _rejected(_: Request, exc: RejectedInput):
        return error_response(422, message_of(exc))

    @app.exception_handler(QuotaExceeded)
    async def _quota(_: Request, exc: QuotaExceeded):
        return error_response(429, message_of(exc))

    @app.exception_handler(ServiceUnavailable)
    async def _unavailable(_: Request, exc: ServiceUnavailable):
        log.error("%s: %s", type(exc).__name__, exc.detail)
        return error_response(503, translate(exc.public_message_code))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = _HTTP_MESSAGES.get(exc.status_code)
        message = translate(code) if code else (
            exc.detail if isinstance(exc.detail, str) else translate("error.invalid-request"))
        return error_response(exc.status_code, message)

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception):
        log.error("Unhandled error: %s", exc, exc_info=exc)
        return error_response(500, translate("error.unexpected"))
