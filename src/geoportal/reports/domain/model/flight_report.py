"""The palm inventory of a flight, already read and validated."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from .value_objects import PALM_SPECIES


@dataclass(frozen=True)
class ReportFact:
    """A figure of the flight. `number` is None when the value is text (a drone, a time)."""

    key: str
    value: str
    number: Decimal | None
    unit: str | None


@dataclass(frozen=True)
class PhotoResult:
    index: int
    filename: str
    palms: int
    lat: float
    lon: float


@dataclass(frozen=True)
class FlightReport:
    format_version: str
    generated_at: datetime
    flight_code: str
    zone: str | None
    version: str | None
    captured_on: date | None
    source_folder: str
    photos_skipped: int
    facts: tuple[ReportFact, ...]
    photos: tuple[PhotoResult, ...]
    source_text: str  # the received JSON

    @property
    def photos_total(self) -> int:
        return len(self.photos) + self.photos_skipped

    @property
    def palms(self) -> dict[str, int]:
        """Palms of the flight by species key."""
        values = {f.key: f.value for f in self.facts}
        return {key: int(values[f"palms_{key}"]) for key in PALM_SPECIES}
