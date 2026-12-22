
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping

from geoportal.shared.domain.messages import Message

from .model.value_objects import PALM_SPECIES, IndexStatus, ReportStatus


def chat_unavailable_reason(status: str | None, index: str | None) -> Message | None:
    """None if the chat is available; otherwise the reason, in the user's words."""
    if status is None:
        return Message.of("chat.unavailable.no-report")
    if status == ReportStatus.FAILED:
        return Message.of("chat.unavailable.report-failed")
    if status != ReportStatus.READY or index in (None, IndexStatus.PENDING, IndexStatus.INDEXING):
        return Message.of("chat.unavailable.processing")
    if index == IndexStatus.FAILED:
        return Message.of("chat.unavailable.index-failed")
    return None


def can_be_replaced(status: str | None, index: str | None) -> bool:
    """Only a report that could not be processed gives its place to another PDF."""
    return ReportStatus.FAILED == status or IndexStatus.FAILED == index


def sanitized_filename(name: str | None) -> str:
    if not name or not name.strip():
        return "report.pdf"
    clean = re.sub(r"[\x00-\x1f\x7f<>\"'\\/]", "", name).strip()
    if not clean:
        return "report.pdf"
    return clean[:200]


def _species_key(name: str) -> str:
    plain = unicodedata.normalize("NFD", name.strip().lower())
    return "".join(c for c in plain if unicodedata.category(c) != "Mn")


def palm_mismatch(report: Mapping[str, int], layer: Mapping[str, int]) -> Message | None:
    """Do the PDF and the KML count the same palms? If not, they may be of different flights.

    `report`: palms by species key; `layer`: elements of the KML by the name of their species.
    Empty (another kind of report or of KML): there is nothing to compare."""
    if not report or not layer:
        return None
    counted: dict[str, int] = {}
    for name, count in layer.items():
        counted[_species_key(name)] = counted.get(_species_key(name), 0) + count
    if counted == {k: n for k, n in report.items() if n}:
        return None
    names = {**PALM_SPECIES, **{k: k for k in counted if k not in PALM_SPECIES}}
    write = lambda counts: ", ".join(  # noqa: E731
        f"{name}: {counts.get(key, 0)}" for key, name in names.items())
    return Message.of("report.warning.palms-mismatch", report=write(report), layer=write(counted))
