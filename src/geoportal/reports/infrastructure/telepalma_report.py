"""Reader of `datos_vuelo.json`, the flight data that Telepalma exports for the geoportal.

The contract is written by `telepalma/modules/export/flight_data.py`: an incompatible change
raises its `version`. Everything is checked before accepting the file; nothing is corrected
or filled in.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from geoportal.reports.domain.exceptions import ReportRejected
from geoportal.reports.domain.model.flight_report import FlightReport, PhotoResult, ReportFact
from geoportal.reports.domain.model.value_objects import FLIGHT_CODE_PATTERN, PALM_SPECIES

SCHEMA = "telepalma-flight-report"
VERSION = 2
FORMAT_VERSION = f"telepalma-{VERSION}"
MAX_PHOTOS = 20_000

_ZONE_VERSION = re.compile(r"^.+-(?P<zone>z\d{1,6})-(?P<version>v\d{1,6})$")

# No control characters: they reach the database, the page and the language model.
_Text = Annotated[str, Field(min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f]+$")]
_Count = Annotated[int, Field(ge=0, le=10_000_000)]
_Time = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d:[0-5]\d$")]


class _Strict(BaseModel):
    """Exact types (no «"41"» for 41). Unknown keys are ignored: the version may grow."""

    model_config = ConfigDict(strict=True, frozen=True, allow_inf_nan=False)


class _Flight(_Strict):
    code: Annotated[str, Field(pattern=FLIGHT_CODE_PATTERN)]
    folder: _Text
    captured_on: date | None
    first_photo_time: _Time | None
    last_photo_time: _Time | None
    drone: _Text | None
    altitude_m: Annotated[float, Field(gt=0, le=10_000)] | None
    gsd_cm_px: Annotated[float, Field(gt=0, le=1_000)] | None
    area_ha: Annotated[float, Field(ge=0, le=1_000_000)] | None
    crs: Annotated[str, Field(pattern=r"^EPSG:\d{4,6}$")] | None


class _Photos(_Strict):
    total: _Count
    processed: Annotated[int, Field(ge=1, le=MAX_PHOTOS)]
    skipped: _Count


class _Species(_Strict):
    key: _Text
    count: _Count


class _Inventory(_Strict):
    total: _Count
    species: Annotated[list[_Species], Field(max_length=50)]


class _Method(_Strict):
    model: _Text | None
    min_confidence: Annotated[float, Field(ge=0, le=1)] | None
    min_views: Annotated[int, Field(ge=1, le=1_000)] | None
    canopy_height_m: Annotated[float, Field(ge=0, le=200)] | None


class _Photo(_Strict):
    id: Annotated[int, Field(ge=1, le=MAX_PHOTOS)]
    file: _Text
    palms: _Count
    lat: Annotated[float, Field(ge=-90, le=90)]
    lon: Annotated[float, Field(ge=-180, le=180)]


class _Report(_Strict):
    schema_: Literal["telepalma-flight-report"] = Field(alias="schema")
    version: Literal[2]
    generated_at: AwareDatetime
    flight: _Flight
    photos: _Photos
    inventory: _Inventory
    method: _Method
    photo_results: Annotated[list[_Photo], Field(max_length=MAX_PHOTOS)]

    @model_validator(mode="after")
    def _figures_agree(self) -> _Report:
        keys = sorted(s.key for s in self.inventory.species)
        if keys != sorted(PALM_SPECIES):
            raise ValueError(f"inventory.species must be exactly {sorted(PALM_SPECIES)}, found {keys}")
        counted = sum(s.count for s in self.inventory.species)
        if counted != self.inventory.total:
            raise ValueError(f"inventory.total is {self.inventory.total} but its species add up to {counted}")
        p = self.photos
        if p.total != p.processed + p.skipped:
            raise ValueError(f"photos.total is {p.total}, not processed + skipped ({p.processed + p.skipped})")
        if len(self.photo_results) != p.processed:
            raise ValueError(f"photos.processed is {p.processed} but there are {len(self.photo_results)} rows")
        repeated = [i for i, n in Counter(r.id for r in self.photo_results).items() if n > 1]
        if repeated:
            raise ValueError(f"repeated photo ids: {repeated[:5]}")
        over = next((r.id for r in self.photo_results if r.palms > self.inventory.total), None)
        if over is not None:
            raise ValueError(f"photo {over} has more palms than the whole inventory")
        return self


@dataclass(frozen=True)
class ReportField:
    key: str
    section: str  # processing | results | parameters
    unit: str | None = None


FIELDS = (
    ReportField("total_images", "processing"),
    ReportField("processed_images_ok", "processing"),
    ReportField("failed_images", "processing"),
    ReportField("first_photo_time", "processing"),
    ReportField("last_photo_time", "processing"),
    ReportField("palms_total", "results"),
    *(ReportField(f"palms_{key}", "results") for key in PALM_SPECIES),
    ReportField("photographed_area_ha", "results", "ha"),
    ReportField("palms_per_ha", "results", "palmeras/ha"),
    ReportField("drone", "parameters"),
    ReportField("flight_altitude_m", "parameters", "m"),
    ReportField("gsd_cm_px", "parameters", "cm/px"),
    ReportField("coordinate_system", "parameters"),
    ReportField("detection_model", "parameters"),
    ReportField("min_confidence", "parameters"),
    ReportField("min_views", "parameters"),
    ReportField("canopy_height_m", "parameters", "m"),
)

SECTION_OF = {f.key: f.section for f in FIELDS}


def _reasons(exc: ValidationError) -> str:
    """Where and why, without echoing the received value."""
    reasons = []
    for e in exc.errors(include_url=False, include_input=False)[:3]:
        where = ".".join(str(part) for part in e["loc"])
        reasons.append(f"{where}: {e['msg']}" if where else e["msg"])
    return "; ".join(reasons)


def _values(r: _Report) -> dict[str, Any]:
    f, m, total = r.flight, r.method, r.inventory.total
    return {
        "total_images": r.photos.total, "processed_images_ok": r.photos.processed,
        "failed_images": r.photos.skipped,
        "first_photo_time": f.first_photo_time, "last_photo_time": f.last_photo_time,
        "palms_total": total,
        **{f"palms_{s.key}": s.count for s in r.inventory.species},
        "photographed_area_ha": f.area_ha,
        "palms_per_ha": round(total / f.area_ha, 1) if f.area_ha else None,
        "drone": f.drone, "flight_altitude_m": f.altitude_m, "gsd_cm_px": f.gsd_cm_px,
        "coordinate_system": f.crs, "detection_model": m.model,
        "min_confidence": m.min_confidence, "min_views": m.min_views,
        "canopy_height_m": m.canopy_height_m,
    }


def _facts(r: _Report) -> tuple[ReportFact, ...]:
    """Only what Telepalma measured: a missing value is not written as a figure."""
    values = _values(r)
    return tuple(
        ReportFact(f.key, str(v), None if isinstance(v, str) else Decimal(str(v)), f.unit)
        for f in FIELDS if (v := values[f.key]) is not None)


class TelepalmaReportReader:
    """Implements `ReportReader`."""

    def read(self, content: bytes) -> FlightReport:
        try:
            text = content.decode("utf-8-sig")
            header = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise ReportRejected("report.not-json") from exc
        if not isinstance(header, dict) or header.get("schema") != SCHEMA:
            raise ReportRejected("report.unknown-format")
        if header.get("version") != VERSION:
            raise ReportRejected("report.unsupported-version", version=str(header.get("version"))[:20])
        try:
            r = _Report.model_validate_json(text)
        except ValidationError as exc:
            raise ReportRejected("report.invalid-data", detail=_reasons(exc)) from exc

        zone = _ZONE_VERSION.match(r.flight.code)
        return FlightReport(
            format_version=FORMAT_VERSION,
            generated_at=r.generated_at,
            flight_code=r.flight.code,
            zone=zone["zone"] if zone else None,
            version=zone["version"] if zone else None,
            captured_on=r.flight.captured_on,
            source_folder=r.flight.folder,
            photos_skipped=r.photos.skipped,
            facts=_facts(r),
            photos=tuple(PhotoResult(p.id, p.file, p.palms, p.lat, p.lon) for p in r.photo_results),
            source_text=text,
        )
