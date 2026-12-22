"""Value Objects of the reports context."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

FLIGHT_CODE_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,62}[a-z0-9]$"

PDF_MAGIC = b"%PDF-"

#: Species of the palm inventory (key → name). Adding one also needs its `fact.palms_<key>` messages.
PALM_SPECIES = {"huasai": "Huasaí", "ungurahui": "Ungurahui", "aguaje": "Aguaje"}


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
