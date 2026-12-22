"""Reader of the Telepalma report: the JSON the PDF carries as an embedded file.

The text of the pages is never interpreted. The contract is written by
`telepalma/modules/export/flight_data.py`: an incompatible change raises its `version`.
Everything is checked before accepting the PDF; nothing is corrected or filled in.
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

from geoportal.reports.domain.model.value_objects import FLIGHT_CODE_PATTERN, PALM_SPECIES

from .models import ErrorCode, Flight, ImageResult, ImageStatus, ParsedReport, SummaryFact

ATTACHMENT_NAME = "telepalma.json"
SCHEMA = "telepalma-flight-report"
VERSION = 1
TEMPLATE = f"telepalma-{VERSION}"
MAX_BYTES = 8 * 1024 * 1024
MAX_PHOTOS = 20_000

_ZONE_VERSION = re.compile(r"^.+-(?P<zone>z\d{1,6})-(?P<version>v\d{1,6})$")

# No control characters: they reach the database, the page and the language model.
_Text = Annotated[str, Field(min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f]+$")]
_Count = Annotated[int, Field(ge=0, le=10_000_000)]
_Time = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d:[0-5]\d$")]


class _Strict(BaseModel):
    """Exact types (no «"41"» for 41). Unknown keys are ignored: version 1 may grow."""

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
    version: Literal[1]
    generated_at: AwareDatetime
    flight: _Flight
    photos: _Photos
    inventory: _Inventory
    method: _Method
    photo_results: Annotated[list[_Photo], Field(max_length=MAX_PHOTOS)]
    pages: Annotated[dict[_Text, Annotated[int, Field(ge=1)]], Field(max_length=50)]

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
    page: str     # part of the report where the PDF shows it
    unit: str | None = None


FIELDS = (
    ReportField("total_images", "processing", "flight"),
    ReportField("processed_images_ok", "processing", "flight"),
    ReportField("failed_images", "processing", "flight"),
    ReportField("first_photo_time", "processing", "flight"),
    ReportField("last_photo_time", "processing", "flight"),
    ReportField("palms_total", "results", "inventory"),
    *(ReportField(f"palms_{key}", "results", "inventory") for key in PALM_SPECIES),
    ReportField("photographed_area_ha", "results", "flight", "ha"),
    ReportField("palms_per_ha", "results", "inventory", "palmeras/ha"),
    ReportField("drone", "parameters", "flight"),
    ReportField("flight_altitude_m", "parameters", "flight", "m"),
    ReportField("gsd_cm_px", "parameters", "flight", "cm/px"),
    ReportField("coordinate_system", "parameters", "flight"),
    ReportField("detection_model", "parameters", "method"),
    ReportField("min_confidence", "parameters", "method"),
    ReportField("min_views", "parameters", "method"),
    ReportField("canopy_height_m", "parameters", "method", "m"),
)

SECTION_OF = {f.key: f.section for f in FIELDS}
PAGE_OF = {f.key: f.page for f in FIELDS}


def is_telepalma(template_version: str | None) -> bool:
    return bool(template_version) and template_version.startswith("telepalma-")


def pages_of(raw_text: str | None) -> dict[str, int]:
    """Page of each part of an already validated report."""
    return json.loads(raw_text)["pages"] if raw_text else {}


def failed(code: str, reason: str, page_count: int) -> ParsedReport:
    return ParsedReport(status="FAILED", template_version=None, generated_at=None,
                        page_count=page_count, error_code=code, error_message=reason)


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


def _facts(r: _Report) -> list[SummaryFact]:
    values = _values(r)
    facts = []
    for field in FIELDS:
        value = values[field.key]
        if value is None:
            continue  # Telepalma did not have it: it is not an unreadable figure
        number = None if isinstance(value, str) else Decimal(str(value))
        facts.append(SummaryFact(field.key, str(value), number, field.unit, 1.0, str(value)))
    return facts


def read(content: bytes, page_count: int) -> ParsedReport:
    """Validates the embedded JSON. It does not raise because of the content: it returns the failure."""
    try:
        raw_text = content.decode("utf-8")
        header = json.loads(raw_text)
    except (ValueError, RecursionError) as exc:
        return failed(ErrorCode.INVALID_DATA, f"the embedded data is not JSON ({type(exc).__name__})",
                      page_count)
    if not isinstance(header, dict) or header.get("schema") != SCHEMA:
        return failed(ErrorCode.INVALID_DATA, "the embedded data is not a Telepalma report", page_count)
    if header.get("version") != VERSION:
        return failed(ErrorCode.UNSUPPORTED_VERSION, str(header.get("version"))[:20], page_count)
    try:
        r = _Report.model_validate_json(content)
    except ValidationError as exc:
        return failed(ErrorCode.INVALID_DATA, _reasons(exc), page_count)
    beyond = [k for k, page in r.pages.items() if page > page_count]
    if beyond:
        return failed(ErrorCode.INVALID_DATA, f"pages: the PDF has only {page_count}", page_count)

    zone = _ZONE_VERSION.match(r.flight.code)
    return ParsedReport(
        status="READY",
        template_version=TEMPLATE,
        generated_at=r.generated_at,
        page_count=page_count,
        flight=Flight(r.flight.code, zone["zone"] if zone else None,
                      zone["version"] if zone else None, r.flight.captured_on, r.flight.folder),
        summary_facts=_facts(r),
        # Without coverage or area: Telepalma counts palms, it does not measure aguajal.
        image_results=[ImageResult(p.id, p.file, True, ImageStatus.OK, None, None, p.palms,
                                   Decimal(str(p.lat)), Decimal(str(p.lon)))
                       for p in r.photo_results],
        raw_text=raw_text,
        skipped_images=r.photos.skipped,
    )
