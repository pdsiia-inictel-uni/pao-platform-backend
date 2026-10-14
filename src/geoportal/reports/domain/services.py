"""Domain services of the reports context: chat availability, consistency
between the report and the layers of the flight, and file name sanitizing."""

from __future__ import annotations

import re

from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import Extent

from .model.value_objects import Finding, IndexStatus, PublishedRaster, ReportStatus, Severity


def chat_unavailable_reason(status: str | None, index: str | None) -> Message | None:
    """`None` if the chat is available; otherwise the reason, in the user's words.

    The chat is ONLY about the confirmed PDF: it requires the extracted report
    (READY) and its fragments indexed for the semantic search (index READY).
    """
    if status is None:
        return Message.of("chat.unavailable.no-report")
    if status == ReportStatus.FAILED:
        return Message.of("chat.unavailable.report-failed")
    if status != ReportStatus.READY or index in (None, IndexStatus.PENDING, IndexStatus.INDEXING):
        return Message.of("chat.unavailable.processing")
    if index == IndexStatus.FAILED:
        return Message.of("chat.unavailable.index-failed")
    return None


_PUBLISHABLE = ("coverage_raster", "kmz")


def _without_extension(name: str | None) -> str:
    if not name:
        return ""
    dot = name.rfind(".")
    return name[:dot] if dot > 0 else name


def _coordinates(e: Extent) -> str:
    return f"({e.min_x:.4f}, {e.min_y:.4f}) – ({e.max_x:.4f}, {e.max_y:.4f})"


def compare_with_layers(declared: dict[str, str], published: list[PublishedRaster],
                        box: Extent | None) -> list[Finding]:
    """Compares what the report DECLARES with what is PUBLISHED.

    Names can deceive (a rename); geometry cannot: if the orthophoto does not
    overlap the points of the report, it belongs to another flight.
    """
    if not declared:
        return [Finding("NO_REPORT", Severity.WARNING, Message.of("validation.no-report"))]
    if not published:
        return [Finding("NO_LAYER", Severity.WARNING,
                        Message.of("validation.no-layer", file=declared.get("kmz", "KMZ")))]
    findings: list[Finding] = []
    bases = [_without_extension(v) for k, v in declared.items() if k in _PUBLISHABLE]
    for raster in published:
        base = _without_extension(raster.title)
        if not any(d.lower() == base.lower() for d in bases):
            findings.append(Finding(
                "UNDECLARED_NAME", Severity.WARNING,
                Message.of("validation.undeclared-name", title=raster.title,
                           declared=", ".join(bases))))
    if box is not None:
        for raster in published:
            e = raster.extent
            overlap = (e.min_x <= box.max_x and e.max_x >= box.min_x
                       and e.min_y <= box.max_y and e.max_y >= box.min_y)
            if not overlap:
                findings.append(Finding(
                    "OUT_OF_AREA", Severity.SEVERE,
                    Message.of("validation.out-of-area", title=raster.title,
                               layer_extent=_coordinates(e), report_extent=_coordinates(box))))
                continue
            t = 0.0001
            contains = (e.min_x - t <= box.min_x and e.max_x + t >= box.max_x
                        and e.min_y - t <= box.min_y and e.max_y + t >= box.max_y)
            if not contains:
                findings.append(Finding(
                    "PARTIAL_COVERAGE", Severity.WARNING,
                    Message.of("validation.partial-coverage", title=raster.title)))
    if not findings:
        findings.append(Finding("CONSISTENT", Severity.OK, Message.of("validation.consistent")))
    return findings


def sanitized_filename(name: str | None) -> str:
    if not name or not name.strip():
        return "report.pdf"
    clean = re.sub(r"[\x00-\x1f\x7f<>\"'\\/]", "", name).strip()
    if not clean:
        return "report.pdf"
    return clean[:200]
