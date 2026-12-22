"""Cutting of the report into fragments retrievable by semantic search."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Protocol

from .model.fragments import Fact, Fragment, FragmentKind, ImageRow, ReportKind, ReportToIndex

CHUNK_SIZE = 1100
OVERLAP = 180


class Wording(Protocol):
    """Writes catalog messages and figures in one language."""

    def __call__(self, code: str, **params: Any) -> str: ...

    def number(self, value: Decimal | int | float) -> str: ...


def _date(d, w: Wording) -> str:
    return d.strftime(w("format.date")) if d else w("fragment.date.none")


def _value(f: Fact, w: Wording) -> str:
    if not f.readable:
        original = w("fragment.value.original", text=f.original_text) if f.original_text else ""
        return w("fragment.value.unreadable", original=original)
    if f.number is not None:
        text = w.number(f.number)
        return f"{text} {f.unit}" if f.unit else text
    return f.value if f.value is not None else w("fragment.value.none")


def _image(r: ImageRow, flight: str, w: Wording) -> str:
    parts = [w("fragment.image.header", index=r.index, flight=flight, file=r.file),
             w("fragment.image.status", status=w(f"image-status.{r.status}"),
               meaning=w(f"image-status.{r.status}.meaning"))]
    if r.is_selected is not None:
        parts.append(w("fragment.image.selected", answer=w("common.yes" if r.is_selected
                                                            else "common.no")))
    if r.status == "OK":
        no_data = w("fragment.no-data")
        parts.append(w(
            "fragment.image.measurements",
            coverage=f"{w.number(r.coverage_pct)} %" if r.coverage_pct is not None else no_data,
            area=f"{w.number(r.area_m2)} m²" if r.area_m2 is not None else no_data,
            trees=w.number(r.trees) if r.trees is not None else no_data))
    else:
        parts.append(w("fragment.image.no-measurements"))
    if r.lat is not None and r.lon is not None:
        parts.append(w("fragment.image.gps", lat=w.number(Decimal(str(r.lat))),
                       lon=w.number(Decimal(str(r.lon)))))
    return " ".join(parts)


def _photo(r: ImageRow, flight: str, w: Wording) -> str:
    text = w("fragment.palms.photo", index=r.index, flight=flight, file=r.file,
             palms=w.number(r.trees or 0))
    if r.lat is not None and r.lon is not None:
        text += " " + w("fragment.image.gps", lat=w.number(Decimal(str(r.lat))),
                        lon=w.number(Decimal(str(r.lon))))
    return text


def _inventory(r: ReportToIndex, w: Wording) -> list[tuple[str, str, int | None]]:
    """What a palm inventory says beyond its loose figures: (title, text, page)."""
    values = {f.key: f.number for f in r.facts if f.number is not None}
    species = [(k.removeprefix("palms_"), n) for k, n in values.items()
               if k.startswith("palms_") and k not in ("palms_total", "palms_per_ha")]
    ranking = sorted(species, key=lambda s: -s[1])
    result = [(w("fragment.palms.inventory.title"),
               w("fragment.palms.inventory", flight=r.flight_code, total=w.number(values["palms_total"]),
                 items="; ".join(w("fragment.palms.species", species=w(f"species.{k}"), count=w.number(n))
                                 for k, n in ranking)), r.page_of.get("inventory"))]
    top = sorted((i for i in r.images if i.trees), key=lambda i: (-i.trees, i.index))[:5]
    if top:
        result.append((w("fragment.palms.top-photos.title"),
                       w("fragment.palms.top-photos", flight=r.flight_code, items="; ".join(
                           w("fragment.palms.top-photos.item", index=i.index, file=i.file,
                             palms=w.number(i.trees)) for i in top),
                         total=w.number(values["palms_total"])), r.page_of.get("photos")))
    if "map" in r.page_of:
        result.append((w("fragment.palms.map.title"),
                       w("fragment.palms.map", flight=r.flight_code, page=r.page_of["map"]),
                       r.page_of["map"]))
    for key, _ in species:
        page = r.page_of.get(f"heatmap_{key}")
        if page:
            result.append((w("fragment.palms.heatmap.title", species=w(f"species.{key}")),
                           w("fragment.palms.heatmap", species=w(f"species.{key}"),
                             flight=r.flight_code, page=page), page))
    return result


def _statistics(images: list[ImageRow], flight: str, w: Wording) -> list[tuple[str, str]]:
    if not images:
        return []
    computed = w("fragment.computed", flight=flight)
    ok = [i for i in images if i.status == "OK"]
    failed = [i for i in images if i.status == "FAILED"]
    pending = [i for i in images if i.status == "PENDING"]
    result = [(w("fragment.stats.by-status.title"),
               w("fragment.stats.by-status", computed=computed, rows=len(images), ok=len(ok),
                 failed=len(failed), pending=len(pending)))]
    if failed:
        result.append((w("fragment.stats.failed.title"),
                       w("fragment.stats.failed", computed=computed,
                         ids=", ".join(str(i.index) for i in failed))))
    with_trees = [i for i in ok if i.trees is not None]
    if with_trees:
        top = sorted(with_trees, key=lambda i: (-i.trees, i.index))[:5]
        result.append((w("fragment.stats.most-trees.title"),
                       w("fragment.stats.most-trees", computed=computed, items="; ".join(
                           w("fragment.stats.most-trees.item", index=i.index, file=i.file,
                             trees=w.number(i.trees)) for i in top))))
        result.append((w("fragment.stats.tree-sum.title"),
                       w("fragment.stats.tree-sum", computed=computed, images=len(with_trees),
                         trees=w.number(sum(i.trees for i in with_trees)))))
    with_area = [i for i in ok if i.area_m2 is not None]
    if with_area:
        result.append((w("fragment.stats.area-sum.title"),
                       w("fragment.stats.area-sum", computed=computed, images=len(with_area),
                         area=w.number(sum(i.area_m2 for i in with_area)))))
    with_coverage = [i for i in ok if i.coverage_pct is not None]
    if with_coverage:
        highest = sorted(with_coverage, key=lambda i: (-i.coverage_pct, i.index))[:5]
        lowest = sorted(with_coverage, key=lambda i: (i.coverage_pct, i.index))[:5]
        item = lambda i: w("fragment.stats.coverage.item", index=i.index,  # noqa: E731
                           coverage=w.number(i.coverage_pct))
        result.append((w("fragment.stats.highest-coverage.title"),
                       w("fragment.stats.highest-coverage", computed=computed,
                         items="; ".join(item(i) for i in highest))))
        result.append((w("fragment.stats.lowest-coverage.title"),
                       w("fragment.stats.lowest-coverage", computed=computed,
                         items="; ".join(item(i) for i in lowest))))
    return result


def strip_table_rows(text: str, files: set[str]) -> str:
    """Removes the rows of the detail table from the text of the page."""
    if not files:
        return text
    return "\n".join(line for line in text.splitlines()
                     if not any(word in files for word in line.split()))


def chunk(text: str, size: int = CHUNK_SIZE, overlap: int = OVERLAP) -> list[str]:
    """Chunks made of whole lines, overlapping so as not to split an idea in two."""
    lines = [line.rstrip() for line in (text or "").splitlines() if line.strip()]
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for line in lines:
        if length + len(line) > size and current:
            chunks.append("\n".join(current))
            # Carries the last lines over as overlap.
            carried: list[str] = []
            total = 0
            for previous in reversed(current):
                if total + len(previous) > overlap:
                    break
                carried.insert(0, previous)
                total += len(previous)
            current, length = carried, total
        current.append(line)
        length += len(line)
    if current:
        chunks.append("\n".join(current))
    return chunks


def build_fragments(r: ReportToIndex, w: Wording) -> list[Fragment]:
    fragments: list[Fragment] = []

    def add(kind: str, title: str, text: str, **extra: Any) -> None:
        if text and text.strip():
            fragments.append(Fragment(kind, len(fragments), title, text.strip(), **extra))

    dash = "—"
    palms = r.kind == ReportKind.TELEPALMA
    add(FragmentKind.FLIGHT, w("fragment.flight.title", flight=r.flight_code),
        w("fragment.palms.flight" if palms else "fragment.flight", flight=r.flight_code, zone=r.zone or dash, version=r.version or dash,
          date=_date(r.captured_on, w), folder=r.source_folder or w("fragment.folder.none"),
          generated=r.generated_at.strftime(w("format.datetime")) if r.generated_at
          else w("fragment.no-date"),
          file=r.file_name, pages=len(r.pages)))

    if palms:
        for title, text, page in _inventory(r, w):
            add(FragmentKind.SUMMARY, title, text, page=page, metadata={"section": "inventory"})

    sections: dict[str, list[Fact]] = {}
    for f in r.facts:
        sections.setdefault(f.section, []).append(f)
    for section_key, facts in sections.items():
        section = w(f"report-section.{section_key}")
        # The whole section, for the overall questions («summarize the results»)…
        add(FragmentKind.SUMMARY, section,
            w("fragment.section", section=section, flight=r.flight_code) + "\n"
            + "\n".join(w("fragment.section.item", label=w(f"fact.{f.key}"), value=_value(f, w))
                        for f in facts),
            metadata={"section": section_key, "keys": [f.key for f in facts]})
        # …and each fact separately, for the concrete question.
        for f in facts:
            label = w(f"fact.{f.key}")
            add(FragmentKind.SUMMARY, label,
                w("fragment.fact", label=label, flight=r.flight_code, section=section,
                  value=_value(f, w)), page=f.page,
                metadata={"section": section_key, "key": f.key, "readable": f.readable})

    # The photos of an inventory overlap: adding up their counts would repeat palms.
    for title, text in [] if palms else _statistics(r.images, r.flight_code, w):
        add(FragmentKind.SUMMARY, title, text, metadata={"section": "statistics", "computed": True})

    if r.files:
        add(FragmentKind.FILES, w("fragment.files.title"),
            w("fragment.files", flight=r.flight_code, items="; ".join(
                f"{w(f'asset.{k}')}: {v}" for k, v in r.files.items())))

    for row in r.images:
        metadata: dict[str, Any] = {"status": row.status}
        if row.lat is not None and row.lon is not None:
            metadata.update({"lat": row.lat, "lon": row.lon})
        add(FragmentKind.IMAGE, w("fragment.image.title", index=row.index),
            (_photo if palms else _image)(row, r.flight_code, w), image_index=row.index, metadata=metadata)

    image_files = {row.file for row in r.images}
    for number, text in enumerate(r.pages, start=1):
        for part, piece in enumerate(chunk(strip_table_rows(text, image_files))):
            add(FragmentKind.PAGE, w("fragment.page.title", page=number), piece, page=number,
                metadata={"part": part})
    return fragments
