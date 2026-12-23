"""What gets indexed: the registered report, and the fragments cut from it."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any


class FragmentKind:
    """The blocks of the Telepalma JSON; IMAGE is one row of its `photo_results`."""

    FLIGHT = "FLIGHT"
    PHOTOS = "PHOTOS"
    INVENTORY = "INVENTORY"
    METHOD = "METHOD"
    IMAGE = "IMAGE"


#: `metadata.key` of the fragment with the count of every species.
SPECIES_KEY = "species"


@dataclass(frozen=True)
class Fact:
    key: str
    section: str  # flight | photos | inventory | method
    value: str
    number: Decimal | None
    unit: str | None


@dataclass(frozen=True)
class ImageRow:
    index: int
    file: str
    palms: int
    lat: float
    lon: float


@dataclass(frozen=True)
class ReportToIndex:
    flight_code: str
    zone: str | None
    version: str | None
    captured_on: date | None
    source_folder: str | None
    generated_at: datetime | None
    file_name: str
    facts: list[Fact] = field(default_factory=list)
    images: list[ImageRow] = field(default_factory=list)


@dataclass(frozen=True)
class Fragment:
    kind: str
    position: int
    title: str
    text: str
    image_index: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
