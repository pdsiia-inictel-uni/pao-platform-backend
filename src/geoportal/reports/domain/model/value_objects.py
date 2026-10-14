"""Value Objects of the reports context."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import Extent

FLIGHT_CODE_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,62}[a-z0-9]$"

PDF_MAGIC = b"%PDF-"


def is_pdf(header: bytes) -> bool:
    return header[:len(PDF_MAGIC)] == PDF_MAGIC


@dataclass(frozen=True)
class FlightReference:
    id: int
    code: str
    captured_on: date | None


class ReportStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    READY = "READY"
    FAILED = "FAILED"


class IndexStatus(str, Enum):
    PENDING = "PENDING"
    INDEXING = "INDEXING"
    READY = "READY"
    FAILED = "FAILED"


class Severity(str, Enum):
    OK = "OK"
    WARNING = "WARNING"
    SEVERE = "SEVERE"


@dataclass(frozen=True)
class Finding:
    code: str
    severity: Severity
    message: Message


@dataclass(frozen=True)
class PublishedRaster:
    slug: str
    title: str
    extent: Extent
