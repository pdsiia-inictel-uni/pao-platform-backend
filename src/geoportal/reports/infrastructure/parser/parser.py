"""Deterministic extractor of the PDF reports: Telepalma (embedded data) and «Reporte de resultados — Aguajales»."""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pdfplumber
import pypdfium2

from geoportal.reports.infrastructure.pdfium import AttachmentTooLarge, read_attachment
from geoportal.shared.domain.messages import Message

from . import telepalma, template
from .models import (
    Asset,
    ErrorCode,
    Flight,
    ImageResult,
    ImageStatus,
    ParsedReport,
    ReportWarning,
    SummaryFact,
    WarningCode,
)
from .numbers import parse_decimal, parse_gps, parse_integer

log = logging.getLogger(__name__)

# The PDF marks «could not be measured» with a dash.
DASHES = {"-", "–", "—"}

STATUSES = {"ok": ImageStatus.OK, "fallo": ImageStatus.FAILED, "pendiente": ImageStatus.PENDING}

# ID | File | Use | Status | (rest: Coverage Area Trees GPS)
_ROW = re.compile(
    r"^(?P<idx>\d+)\s+"
    r"(?P<file>\S+\.(?:JPG|JPEG|PNG|TIF|TIFF))\s+"
    r"(?P<use>Sí|Si|No)\s+"
    r"(?P<status>OK|Fallo|Pendiente)\s+"
    r"(?P<rest>.*)$",
    re.IGNORECASE,
)

# The rest of the row, with measurements or with dashes.
_MEASUREMENTS = re.compile(
    r"^(?P<coverage>\S+)\s*%\s+"
    r"(?P<area>.+?)\s*m²\s+"
    r"(?P<trees>\S+)\s+"
    r"(?P<gps>.*)$"
)
_NO_MEASUREMENTS = re.compile(
    r"^(?P<coverage>[-–—])\s+"
    r"(?P<area>[-–—])\s+"
    r"(?P<trees>[-–—])\s+"
    r"(?P<gps>.*)$"
)

_GENERATED = re.compile(r"^Generado:\s*(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})")

# DJI_202512180846_012_parinari-z1-v4
_FOLDER = re.compile(
    r"^DJI_(?P<year>\d{4})(?P<month>\d{2})(?P<day>\d{2})(?P<hhmm>\d{4})"
    r"_(?P<seq>\d+)_(?P<code>.+)$"
)
_CODE = re.compile(r"^(?P<base>.+)-(?P<zone>z\d+)-(?P<version>v\d+)$", re.IGNORECASE)

# DJI_20251218091628_0001_V.JPG -> 20251218
_DATE_IN_FILE = re.compile(r"^DJI_(?P<date>\d{8})\d{6}_")


class _Collector:
    def __init__(self) -> None:
        self.warnings: list[ReportWarning] = []

    def warn(self, code: str, message: Message, **detail) -> None:
        self.warnings.append(ReportWarning(code, message, detail))
        log.warning("%s: %s %s", code, message.code, detail or "")


def parse(path: str | Path) -> ParsedReport:
    """Extracts a complete report. It does not raise because of the content: it returns the failure."""
    path = Path(path)

    try:
        embedded = read_attachment(path, telepalma.ATTACHMENT_NAME, telepalma.MAX_BYTES)
    except AttachmentTooLarge as exc:
        return telepalma.failed(ErrorCode.INVALID_DATA, f"the embedded data is too large ({exc})", 0)
    except (pypdfium2.PdfiumError, OSError):
        embedded = None  # the reading of the text, below, explains the failure
    if embedded is not None:
        return telepalma.read(*embedded)

    try:
        with pdfplumber.open(path) as pdf:
            pages = [(p.extract_text() or "") for p in pdf.pages]
    except Exception as exc:  # noqa: BLE001 — any read failure is the same case
        return ParsedReport(
            status="FAILED",
            template_version=None,
            generated_at=None,
            page_count=0,
            error_code=ErrorCode.UNREADABLE_PDF,
            error_message=f"{type(exc).__name__}: {exc}",
        )

    raw_text = "\n".join(pages)
    lines = [line.strip() for line in raw_text.split("\n") if line.strip()]

    verdict = template.detect(lines)
    if not verdict.recognized:
        # Never extract partially from an unknown template.
        return ParsedReport(
            status="FAILED",
            template_version=None,
            generated_at=_generated_at(lines),
            page_count=len(pages),
            raw_text=raw_text,
            error_code=ErrorCode.UNKNOWN_TEMPLATE,
            error_message="; ".join(verdict.reasons),
        )

    collector = _Collector()
    flight = _extract_flight(lines, collector)
    facts = _extract_facts(lines, collector)
    images = _extract_images(lines, collector)
    assets = _extract_assets(lines, collector)

    _check_consistency(facts, images, flight, collector)

    return ParsedReport(
        status="READY",
        template_version=verdict.template_version,
        generated_at=_generated_at(lines),
        page_count=len(pages),
        flight=flight,
        summary_facts=facts,
        image_results=images,
        assets=assets,
        warnings=collector.warnings,
        raw_text=raw_text,
    )


def _generated_at(lines: list[str]) -> datetime | None:
    for line in lines:
        m = _GENERATED.match(line)
        if m:
            return datetime.fromisoformat(m.group("ts").replace(" ", "T"))
    return None


def _extract_flight(lines: list[str], collector: _Collector) -> Flight:
    raw = _value_after(lines, template.IMAGE_FOLDER_LABEL)
    if not raw:
        collector.warn(WarningCode.MISSING_FACT, Message.of("parser.no-image-folder"))
        return Flight(None, None, None, None, None)

    # The path comes with mixed separators (/ and \) depending on the field.
    folder = re.split(r"[\\/]", raw.strip())[-1]

    m = _FOLDER.match(folder)
    if not m:
        collector.warn(WarningCode.UNREADABLE_FIELD, Message.of("parser.folder-pattern"),
                       source_folder=folder)
        return Flight(None, None, None, None, folder)

    try:
        captured = date(int(m.group("year")), int(m.group("month")), int(m.group("day")))
    except ValueError:
        collector.warn(WarningCode.UNREADABLE_FIELD, Message.of("parser.folder-date-invalid"),
                       source_folder=folder)
        captured = None

    code = m.group("code")
    zone = version = None
    if (mc := _CODE.match(code)) is not None:
        zone, version = mc.group("zone"), mc.group("version")
    else:
        # Not fatal: the flight code is still usable as an identity.
        collector.warn(WarningCode.UNREADABLE_FIELD, Message.of("parser.flight-code-pattern"),
                       flight_code=code)

    return Flight(code, zone, version, captured, folder)


def _value_after(lines: list[str], label: str) -> str | None:
    """Returns what follows a label on its same line."""
    for line in lines:
        if line.startswith(label):
            return line[len(label):].strip()
    return None


def _extract_facts(lines: list[str], collector: _Collector) -> list[SummaryFact]:
    fields = sorted(template.FIELDS, key=lambda f: len(f.pdf_label), reverse=True)
    raw_values: dict[str, str] = {}
    for line in lines:
        for field in fields:
            if field.key not in raw_values and line.startswith(field.pdf_label):
                raw_values[field.key] = line[len(field.pdf_label):].strip()
                break

    facts: list[SummaryFact] = []
    for field in template.FIELDS:
        raw = raw_values.get(field.key)
        if raw is None:
            collector.warn(WarningCode.MISSING_FACT,
                           Message.of("parser.label-without-value", label=field.pdf_label),
                           fact_key=field.key)
            facts.append(SummaryFact(field.key, None, None, field.unit, 0.0, None))
            continue
        facts.append(_fact(field, raw, collector))
    return facts


def _fact(field: template.Field, raw: str, collector: _Collector) -> SummaryFact:
    if field.type == template.TEXT:
        return SummaryFact(field.key, raw, None, field.unit, 1.0, raw)

    body = _without_unit(raw, field.unit)
    value = parse_integer(body) if field.type == template.INTEGER else parse_decimal(body)

    if value is None:
        # Confirmed case in the fixture: «pro2c3e,s5a5d %as» in mean coverage.
        collector.warn(WarningCode.UNREADABLE_FIELD,
                       Message.of("parser.fact-unreadable", label=field.pdf_label),
                       fact_key=field.key, raw_source_text=raw)
        return SummaryFact(field.key, None, None, field.unit, 0.0, raw)

    return SummaryFact(
        fact_key=field.key,
        fact_value=str(value),
        numeric_value=Decimal(value) if isinstance(value, int) else value,
        unit=field.unit,
        confidence=1.0,
        raw_source_text=raw,
    )


def _without_unit(raw: str, unit: str | None) -> str:
    if unit and raw.endswith(unit):
        return raw[: -len(unit)].strip()
    return raw


def _extract_images(lines: list[str], collector: _Collector) -> list[ImageResult]:
    rows: list[ImageResult] = []
    seen: set[int] = set()

    for line in lines:
        # The header is repeated on every page.
        if line == template.TABLE_HEADER:
            continue

        m = _ROW.match(line)
        if not m:
            continue

        idx = int(m.group("idx"))
        if idx in seen:
            collector.warn(WarningCode.UNRECOGNIZED_ROW, Message.of("parser.repeated-index"),
                           image_index=idx)
            continue

        row = _row(m, line, collector)
        if row is not None:
            seen.add(idx)
            rows.append(row)

    rows.sort(key=lambda r: r.image_index)
    return rows


def _row(m: re.Match[str], line: str, collector: _Collector) -> ImageResult | None:
    idx = int(m.group("idx"))
    status = STATUSES[m.group("status").lower()]
    rest = m.group("rest").strip()

    coverage = area = None
    trees = None

    if (mm := _MEASUREMENTS.match(rest)) is not None:
        coverage = parse_decimal(mm.group("coverage"))
        area = parse_decimal(mm.group("area"))
        trees = parse_integer(mm.group("trees"))
        raw_gps = mm.group("gps").strip()
        for name, value, text in (
            ("coverage_pct", coverage, mm.group("coverage")),
            ("area_m2", area, mm.group("area")),
            ("tree_count", trees, mm.group("trees")),
        ):
            if value is None:
                collector.warn(WarningCode.UNREADABLE_FIELD,
                               Message.of("parser.cell-unreadable", column=name, row=idx),
                               image_index=idx, raw_source_text=text)
    elif (ms := _NO_MEASUREMENTS.match(rest)) is not None:
        # Row without measurements.
        raw_gps = ms.group("gps").strip()
    else:
        collector.warn(WarningCode.UNRECOGNIZED_ROW, Message.of("parser.row-unrecognized"),
                       image_index=idx, line=line)
        return None

    lat = lon = None
    if raw_gps and raw_gps not in DASHES:
        coordinates = parse_gps(raw_gps)
        if coordinates is None:
            collector.warn(WarningCode.UNREADABLE_GPS, Message.of("parser.gps-unreadable", row=idx),
                           image_index=idx, raw_source_text=raw_gps)
        else:
            lat, lon = coordinates

    return ImageResult(
        image_index=idx,
        filename=m.group("file"),
        is_selected=m.group("use").lower() in ("sí", "si"),
        status=status,
        coverage_pct=coverage,
        area_m2=area,
        tree_count=trees,
        lat=lat,
        lon=lon,
    )


def _extract_assets(lines: list[str], collector: _Collector) -> list[Asset]:
    try:
        start = lines.index(template.SECTION_TITLES[5])
    except ValueError:  # pragma: no cover — the template detection prevents it
        return []

    tail = lines[start + 1:]
    assets: list[Asset] = []
    for label, asset_type in template.ASSETS:
        name = _value_after(tail, label)
        if not name:
            collector.warn(WarningCode.MISSING_FACT,
                           Message.of("parser.asset-missing", label=label),
                           asset_type=asset_type)
            continue
        assets.append(Asset(asset_type, name))
    return assets


def _check_consistency(
    facts: list[SummaryFact],
    images: list[ImageResult],
    flight: Flight,
    collector: _Collector,
) -> None:
    """The summary and the detail table must count the same."""
    by_key = {f.fact_key: f for f in facts}

    def declared(key: str) -> int | None:
        f = by_key.get(key)
        return int(f.numeric_value) if f and f.numeric_value is not None else None

    counts = (
        ("total_images", len(images), "rows"),
        ("processed_images_ok", sum(1 for i in images if i.status == ImageStatus.OK), "ok-rows"),
        ("failed_images", sum(1 for i in images if i.status == ImageStatus.FAILED),
         "failed-rows"),
    )
    for key, counted, what in counts:
        expected = declared(key)
        if expected is not None and expected != counted:
            collector.warn(WarningCode.COUNT_MISMATCH,
                           Message.of(f"parser.count-mismatch.{what}", key=key, declared=expected,
                                      counted=counted),
                           fact_key=key, declared=expected, counted=counted)

    # The date of the folder must match the one in the file names.
    if flight.capture_date is not None:
        expected_date = flight.capture_date.strftime("%Y%m%d")
        mismatching = sorted(
            {
                m.group("date")
                for i in images
                if (m := _DATE_IN_FILE.match(i.filename)) and m.group("date") != expected_date
            }
        )
        if mismatching:
            collector.warn(WarningCode.DATE_MISMATCH, Message.of("parser.image-dates-mismatch"),
                           capture_date=expected_date, found=mismatching)
