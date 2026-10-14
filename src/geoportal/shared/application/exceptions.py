"""Failures of external services. They are translated to 503 with a generic message.

The detail (internal URL, the service response) stays in the log: in a public API
without authentication, a talkative error is a map of the infrastructure for
whoever probes it (OWASP A05).
"""

from __future__ import annotations


class ServiceUnavailable(Exception):
    public_message_code = "error.service-unavailable"

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class MapServerUnavailable(ServiceUnavailable):
    public_message_code = "error.map-server-unavailable"


class ModelUnavailable(ServiceUnavailable):
    public_message_code = "error.model-unavailable"
