"""Structures returned by the parser.

They deliberately mirror the `rag` schema, so persisting them is a mechanical
translation and not a reinterpretation. What is `None` here is `NULL` there.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from geoportal.shared.domain.messages import Message


class ErrorCode:
    """Codes stored in `rag.reports.error_code`."""

    UNKNOWN_TEMPLATE = "UNKNOWN_TEMPLATE"
    UNREADABLE_PDF = "UNREADABLE_PDF"
    NO_FLIGHT = "NO_FLIGHT"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class WarningCode:
    """Codes of NON fatal warnings, stored in `rag.reports.warnings`."""

    UNREADABLE_FIELD = "UNREADABLE_FIELD"
    MISSING_FACT = "MISSING_FACT"
    COUNT_MISMATCH = "COUNT_MISMATCH"
    DATE_MISMATCH = "DATE_MISMATCH"
    UNREADABLE_GPS = "UNREADABLE_GPS"
    UNRECOGNIZED_ROW = "UNRECOGNIZED_ROW"


class ImageStatus:
    OK = "OK"
    FAILED = "FAILED"
    PENDING = "PENDING"


@dataclass(frozen=True)
class ReportWarning:
    code: str
    message: Message
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message.as_dict(), "detail": self.detail}


@dataclass
class Flight:
    flight_code: str | None
    zone: str | None
    version: str | None
    capture_date: date | None
    source_folder: str | None


@dataclass
class SummaryFact:
    """One row of `rag.summary_facts`.

    `confidence = 0.0` with `numeric_value = None` is how the system says «this
    was in the report but could not be read». It is a different state from «it
    was not there», and the chat must be able to tell them apart.
    """

    fact_key: str
    fact_value: str | None
    numeric_value: Decimal | None
    unit: str | None
    confidence: float
    raw_source_text: str | None


@dataclass
class ImageResult:
    """One row of `rag.image_results`.

    For `status = FAILED`, coverage/area/trees are `None` — never 0. The report
    writes «-» and that means «it could not be measured», not «it measured zero».
    The coordinate, on the other hand, DOES come and IS kept: it is what shows on
    the map where the processing gaps were.
    """

    image_index: int
    filename: str
    is_selected: bool | None
    status: str
    coverage_pct: Decimal | None
    area_m2: Decimal | None
    tree_count: int | None
    lat: Decimal | None
    lon: Decimal | None


@dataclass
class Asset:
    asset_type: str
    filename: str


@dataclass
class ParsedReport:
    """Complete result of an extraction."""

    status: str  # READY | FAILED
    template_version: str | None
    generated_at: datetime | None
    page_count: int
    flight: Flight | None = None
    summary_facts: list[SummaryFact] = field(default_factory=list)
    image_results: list[ImageResult] = field(default_factory=list)
    assets: list[Asset] = field(default_factory=list)
    warnings: list[ReportWarning] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    raw_text: str = ""

    def fact(self, fact_key: str) -> SummaryFact | None:
        """Read shortcut, mostly for the tests."""
        return next((f for f in self.summary_facts if f.fact_key == fact_key), None)
