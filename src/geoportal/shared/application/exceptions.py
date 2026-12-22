"""Failures of external services."""

from __future__ import annotations


class ServiceUnavailable(Exception):
    public_message_code = "error.service-unavailable"

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ModelUnavailable(ServiceUnavailable):
    public_message_code = "error.model-unavailable"
