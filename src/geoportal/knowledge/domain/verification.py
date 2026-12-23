"""Checks of an answer against the figures of the report, without any model."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal

from geoportal.shared.domain.figures import ENGLISH, SPANISH, numbers_in

_PALM = r"(?:palmeras?|palms?|arbol(?:es)?|trees?|individuos?|ejemplares|plantas?)"
_PHOTO = r"(?:imagen(?:es)?|images?|fotos?|fotografias?|photos?|pictures?)"
_ID = r"(?:(?:con|with|numero|number|nro|num|no|n|id)\b[.°º]?\s*|#\s*)*"
_NUMBER = r"(?<![\w.,-])(?:\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+|\d+(?:[.,]\d+)?)(?![.,]?\d)"
_GAP = r"[^.;\d]{0,60}?"

_ASKED_PHOTOS = re.compile(rf"\b{_PHOTO}\s+{_ID}(\d+(?:\s*(?:,|y|e|o|and|or)\s*\d+)*)\b")
_ASKED_FILES = re.compile(r"[\w-]+\.(?:jpe?g|png|tiff?)\b")
_CITATION = re.compile(r"\[[^\]]*\]")
_ASIDE = re.compile(r"\([^)\d]*\)")
#: File names, flight codes and labels: their digits are not figures.
_CODE = re.compile(r"\b(?=[\w.-]*[a-z_])(?=[\w.-]*\d)[\w-]+(?:\.\w+)*\b")
_SENTENCE = re.compile(r"(?<=[.;!?])\s+|\n+")
_ELSEWHERE = re.compile(rf"\b(?:total|{_PHOTO})\b")


@dataclass(frozen=True)
class ReportFigures:
    """The counts of the report, to compare them with what an answer claims."""

    total: int | None = None
    species: dict[str, int] = field(default_factory=dict)
    photos: dict[int, int] = field(default_factory=dict)


@dataclass(frozen=True)
class PhotoReferences:
    ids: frozenset[int]
    files: frozenset[str]


def _plain(text: str) -> str:
    """Lowercase and without accents."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def _species(keys: dict[str, int]) -> str:
    return "|".join(rf"\bh?{re.escape(k)}s?\b" for k in keys)


def photos_asked(question: str) -> PhotoReferences:
    """The photos a question names: «imagen 4», «fotos 3 y 5», «DJI_0005_V.JPG»."""
    plain = _plain(question)
    ids = {int(n) for found in _ASKED_PHOTOS.findall(plain) for n in re.findall(r"\d{1,6}", found)}
    return PhotoReferences(frozenset(ids), frozenset(_ASKED_FILES.findall(plain)))


def names_a_species(question: str, figures: ReportFigures) -> bool:
    return bool(figures.species) and bool(re.search(_species(figures.species), _plain(question)))


def _is(raw: str, expected: int) -> bool:
    return any(Decimal(expected) in numbers_in(raw, notation) for notation in (SPANISH, ENGLISH))


def _claims(sentence: str, figures: ReportFigures) -> Iterator[tuple[str, int]]:
    """(figure as written, figure of the report) of each count the sentence attributes."""
    about_a_photo = re.search(rf"\b{_PHOTO}\b", sentence)
    if figures.species:
        species = _species(figures.species)

        def expected(name: str) -> int:
            return next(n for k, n in figures.species.items() if k in name)

        # «56 palmeras de huasaí», and what is left: «huasaí: 56».
        before = re.compile(rf"({_NUMBER})\s+(?:{_PALM}\s+)?(?:(?:de|del|of)\s+)?"
                            rf"(?:(?:la|the)\s+)?(?:(?:especie|species)\s+)?({species})")
        for number, name in before.findall(sentence):
            yield number, expected(name)
        sentence = before.sub(" ; ", sentence)
        after = re.compile(rf"({species})({_GAP})({_NUMBER})(?!\s*(?:%|ha\b|c?m\b|{_PHOTO}\b))")
        for name, gap, number in after.findall(sentence):
            if not _ELSEWHERE.search(gap) and not re.search(species, gap):
                yield number, expected(name)
        if re.search(species, sentence):
            return
    photo = re.compile(rf"\b(?:{_PHOTO}|id)\s+{_ID}(\d+)\b({_GAP})({_NUMBER})\s+{_PALM}\b")
    for index, gap, number in photo.findall(sentence):
        if "total" not in gap and int(index) in figures.photos:
            yield number, figures.photos[int(index)]
    if figures.total is not None and not about_a_photo:
        for number in re.findall(rf"\btotal\s+(?:de\s+|of\s+)?{_PALM}\b{_GAP}({_NUMBER})", sentence):
            yield number, figures.total
        for number in re.findall(rf"({_NUMBER})\s+{_PALM}\s+(?:en|in)\s+total\b", sentence):
            yield number, figures.total


def misattributed_figures(answer: str, figures: ReportFigures) -> list[str]:
    """Figures given to a species, a photo or the total that the report does not give them."""
    clean = _CODE.sub(" ", _ASIDE.sub(" ", _CITATION.sub(" ", _plain(answer).replace("*", ""))))
    return [number for sentence in _SENTENCE.split(clean)
            for number, expected in _claims(sentence, figures) if not _is(number, expected)]
