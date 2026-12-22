"""Error contract of the API: {timestamp, status, error, message, details[]}."""

from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
from typing import Any

from fastapi.responses import JSONResponse


def error_body(status: int, message: str, details: list[str] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "timestamp": datetime.now().isoformat(),
        "status": status,
        "error": HTTPStatus(status).phrase,
        "message": message,
    }
    if details:
        body["details"] = details
    return body


def error_response(status: int, message: str, details: list[str] | None = None,
                   headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(error_body(status, message, details), status_code=status, headers=headers)


def client_ip(headers: dict[str, str] | Any, remote: str | None) -> str:
    """Identifies the client behind the proxy."""
    forwarded = headers.get("x-forwarded-for") if headers else None
    if forwarded and forwarded.strip():
        return forwarded.split(",")[0].strip()
    return remote or "unknown"
