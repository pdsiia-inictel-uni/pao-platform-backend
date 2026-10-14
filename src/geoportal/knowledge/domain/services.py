"""Cutting of the report into fragments retrievable by semantic search.

WHICH FRAGMENTS AND WHY
--------------------------------------------------------------------------
Cutting only the text of the pages would give fragments with the detail table
split in half and figures without their label. So, besides the pages,
STRUCTURED fragments are written from what the deterministic parser already
extracted, each with its full context inside:

  · FLIGHT   — which flight the report is about, when, and where the images come from.
  · SUMMARY  — one per section (processing, results, parameters) and one per
               fact, with its label and unit. An unreadable fact is said to be
               unreadable: the fragment states it and keeps the original text.
  · SUMMARY  — statistics of the detail table computed by the system and
               labelled as such, one per question (which images failed, which
               have the most trees…): a semantic search cannot sort 200 rows,
               but it can find the fragment that already sorted them.
  · IMAGE    — one per row of the table: «how many trees are in image 15?».
  · FILES    — the geospatial files declared by section 6.
  · PAGE     — the literal text of each page, in overlapping chunks and WITHOUT
               the table rows (they are already in IMAGE): it covers anything the
               structured extraction does not collect.

The wording comes from the message catalogs, in the language of the report
(the PDFs are written in Spanish), so the fragments read like the document the
question is about. It is pure domain: it receives data already read and returns
text. It knows nothing about PDFs, databases or models.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Protocol

from .model.fragments import Fact, Fragment, FragmentKind, ImageRow, ReportToIndex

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


def _statistics(images: list[ImageRow], flight: str, w: Wording) -> list[tuple[str, str]]:
    """One question per fragment: a fragment that answers many questions stays
    at middle distance from all of them and wins no search."""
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
    """Removes the rows of the detail table from the text of the page.

    Each row already has its IMAGE fragment, with its figures labelled. Leaving
    them also in the page text produces chunks of 15 rows of numbers without
    labels that look like any numeric question, win the search and confuse the model.
    """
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
    add(FragmentKind.FLIGHT, w("fragment.flight.title", flight=r.flight_code),
        w("fragment.flight", flight=r.flight_code, zone=r.zone or dash, version=r.version or dash,
          date=_date(r.captured_on, w), folder=r.source_folder or w("fragment.folder.none"),
          generated=r.generated_at.strftime(w("format.datetime")) if r.generated_at
          else w("fragment.no-date"),
          file=r.file_name, pages=len(r.pages)))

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
                  value=_value(f, w)),
                metadata={"section": section_key, "key": f.key, "readable": f.readable})

    for title, text in _statistics(r.images, r.flight_code, w):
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
            _image(row, r.flight_code, w), image_index=row.index, metadata=metadata)

    image_files = {row.file for row in r.images}
    for number, text in enumerate(r.pages, start=1):
        for part, piece in enumerate(chunk(strip_table_rows(text, image_files))):
            add(FragmentKind.PAGE, w("fragment.page.title", page=number), piece, page=number,
                metadata={"part": part})
    return fragments
