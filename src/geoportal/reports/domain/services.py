
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping

from geoportal.shared.domain.messages import Message

from .model.value_objects import PALM_SPECIES


def chat_unavailable_reason(index: str | None, *, has_report: bool) -> Message | None:
    """None if the chat is available; otherwise the reason, in the user's words."""
    if not has_report:
        return Message.of("chat.unavailable.no-report")
    if index == "FAILED":
        return Message.of("chat.unavailable.index-failed")
    if index != "READY":
        return Message.of("chat.unavailable.processing")
    return None


def can_be_replaced(index: str | None) -> bool:
    """Only a report that could not be indexed gives its place to another one."""
    return index == "FAILED"


def sanitized_filename(name: str | None) -> str:
    clean = re.sub(r"[\x00-\x1f\x7f<>\"'\\/]", "", name or "").strip()
    return clean[:200] or "report.json"


def _species_key(name: str) -> str:
    plain = unicodedata.normalize("NFD", name.strip().lower())
    return "".join(c for c in plain if unicodedata.category(c) != "Mn")


def palm_mismatch(report: Mapping[str, int], layer: Mapping[str, int]) -> Message | None:
    """Do the report and the KML count the same palms? If not, they may be of different flights.

    `report`: palms by species key; `layer`: elements of the KML by the name of their species,
    empty if the KML is not of Telepalma: there is nothing to compare then."""
    if not layer:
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
