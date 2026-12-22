"""What gets indexed: the report as read by the parser, and the fragments cut from it."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any


class FragmentKind:
    FLIGHT = "FLIGHT"
    SUMMARY = "SUMMARY"
    IMAGE = "IMAGE"
    FILES = "FILES"
    PAGE = "PAGE"


class ReportKind:
    AGUAJAL = "AGUAJAL"      # «Reporte de resultados — Aguajales»: read from the text of the pages
    TELEPALMA = "TELEPALMA"  # palm inventory: read from the data embedded in the PDF


@dataclass(frozen=True)
class Fact:
    key: str
    section: str  # processing | results | parameters
    value: str | None
    number: Decimal | None
    unit: str | None
    readable: bool
    original_text: str | None
    page: int | None = None  # where the PDF shows it, if it is known


@dataclass(frozen=True)
class ImageRow:
    index: int
    file: str
    is_selected: bool | None
    status: str  # OK | FAILED | PENDING
    coverage_pct: Decimal | None
    area_m2: Decimal | None
    trees: int | None
    lat: float | None
    lon: float | None


@dataclass(frozen=True)
class ReportToIndex:
    flight_code: str
    zone: str | None
    version: str | None
    captured_on: date | None
    source_folder: str | None
    generated_at: datetime | None
    file_name: str
    pages: list[str]
    facts: list[Fact] = field(default_factory=list)
    images: list[ImageRow] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)
    kind: str = ReportKind.AGUAJAL
    #: Page of each part of a Telepalma report («inventory», «map», «heatmap_<species>»…).
    page_of: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Fragment:
    kind: str
    position: int
    title: str
    text: str
    page: int | None = None
    image_index: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
