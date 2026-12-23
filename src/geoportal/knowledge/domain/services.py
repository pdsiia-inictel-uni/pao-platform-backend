"""Cutting of the report into fragments retrievable by semantic search."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Protocol

from .model.fragments import (
    SPECIES_KEY,
    Fact,
    Fragment,
    FragmentKind,
    ImageRow,
    ReportToIndex,
)


class Wording(Protocol):
    """Writes catalog messages and figures in one language."""

    def __call__(self, code: str, **params: Any) -> str: ...

    def number(self, value: Decimal | int | float) -> str: ...


def _date(d, w: Wording) -> str:
    return d.strftime(w("format.date")) if d else w("fragment.date.none")


def _value(f: Fact, w: Wording) -> str:
    text = w.number(f.number) if f.number is not None else f.value
    return f"{text} {f.unit}" if f.unit else text


def _photo(r: ImageRow, flight: str, w: Wording) -> str:
    return w("fragment.photo", index=r.index, flight=flight, file=r.file, palms=w.number(r.palms),
             lat=w.number(Decimal(str(r.lat))), lon=w.number(Decimal(str(r.lon))))


def _total(r: ReportToIndex, w: Wording) -> str:
    return w.number(next(f.number for f in r.facts if f.key == "palms_total"))


def _species(r: ReportToIndex, w: Wording) -> str:
    values = {f.key: f.number for f in r.facts if f.number is not None}
    ranking = sorted(((k.removeprefix("palms_"), n) for k, n in values.items()
                      if k.startswith("palms_") and k not in ("palms_total", "palms_per_ha")),
                     key=lambda s: -s[1])
    return w("fragment.inventory", flight=r.flight_code, total=_total(r, w),
             items="; ".join(w("fragment.inventory.species", species=w(f"species.{k}"),
                               count=w.number(n)) for k, n in ranking))


def _top_photos(r: ReportToIndex, w: Wording) -> str | None:
    top = sorted((i for i in r.images if i.palms), key=lambda i: (-i.palms, i.index))[:5]
    if not top:
        return None
    # The photos overlap: adding up their counts would repeat palms.
    return w("fragment.top-photos", flight=r.flight_code, total=_total(r, w), items="; ".join(
        w("fragment.top-photos.item", index=i.index, file=i.file, palms=w.number(i.palms))
        for i in top))


def build_fragments(r: ReportToIndex, w: Wording) -> list[Fragment]:
    fragments: list[Fragment] = []

    def add(kind: str, title: str, text: str, **extra: Any) -> None:
        fragments.append(Fragment(kind, len(fragments), title, text, **extra))

    dash = "—"
    add(FragmentKind.FLIGHT, w("fragment.flight.title", flight=r.flight_code),
        w("fragment.flight", flight=r.flight_code, zone=r.zone or dash, version=r.version or dash,
          date=_date(r.captured_on, w), folder=r.source_folder or dash,
          generated=r.generated_at.strftime(w("format.datetime")), file=r.file_name))
    if r.captured_on:
        add(FragmentKind.FLIGHT, w("fragment.date.title"),
            w("fragment.date", flight=r.flight_code, date=_date(r.captured_on, w)),
            metadata={"key": "captured_on"})

    add(FragmentKind.INVENTORY, w("fragment.inventory.title"), _species(r, w),
        metadata={"key": SPECIES_KEY})
    if top := _top_photos(r, w):
        add(FragmentKind.PHOTOS, w("fragment.top-photos.title"), top, metadata={"key": "top"})

    sections: dict[str, list[Fact]] = {}
    for f in r.facts:
        sections.setdefault(f.section, []).append(f)
    for section_key, facts in sections.items():
        kind, section = section_key.upper(), w(f"report-section.{section_key}")
        # The whole section, for the overall questions («summarize the inventory»)…
        add(kind, section,
            w("fragment.section", section=section, flight=r.flight_code) + "\n"
            + "\n".join(w("fragment.section.item", label=w(f"fact.{f.key}"), value=_value(f, w))
                        for f in facts))
        # …and each fact separately, for the concrete question.
        for f in facts:
            label = w(f"fact.{f.key}")
            add(kind, label, w("fragment.fact", label=label, flight=r.flight_code, section=section,
                               value=_value(f, w)), metadata={"key": f.key})

    for row in r.images:
        add(FragmentKind.IMAGE, w("fragment.photo.title", index=row.index),
            _photo(row, r.flight_code, w), image_index=row.index,
            metadata={"lat": row.lat, "lon": row.lon, "file": row.file.lower()})
    return fragments
