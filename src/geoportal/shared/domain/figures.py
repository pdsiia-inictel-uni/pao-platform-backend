"""Verification of the figures written by a language model.

That the model «only uses the data» is an INSTRUCTION, and a small model can
disobey it without meaning to: rounding 63.63 to 64, writing «about 50 images»
where there were 46, or dragging a digit along. None of that breaks anything
visible: it produces a well written sentence with a wrong number.

So it is checked. Every figure in the generated text is extracted and compared
with the ones the source allows. It is deliberately STRICT: the cost of a false
rejection is a drier sentence; the cost of a false acceptance, a false figure.

Figures are read in the two supported notations: Spanish («77 288,57»), the one
the reports are written in, and English («77,288.57»), the one an answer in
English uses. An answer passes when one of the two readings only contains
allowed figures.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

SPANISH, ENGLISH = "es", "en"

# The guards stop identifiers from being counted as figures
# («parinari-z1-v4», «DJI_..._0164_V.JPG»).
_GUARD_BEFORE, _GUARD_AFTER = r"(?<![A-Za-z0-9_])", r"(?![A-Za-z0-9_])"
_NUMBER = {
    # «77 288,57», «1.355,86», «46», «-4,614531».
    SPANISH: re.compile(_GUARD_BEFORE + r"(?:-?\d{1,3}(?:[   .]\d{3})+(?:,\d+)?|-?\d+(?:[.,]\d+)?)"
                        + _GUARD_AFTER),
    # «77,288.57», «1,355.86», «46», «-4.614531».
    ENGLISH: re.compile(_GUARD_BEFORE + r"(?:-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
                        + _GUARD_AFTER),
}

_VAGUENESS = re.compile(
    r"\b(?:aproximadamente|alrededor de|cerca de|mas o menos|más o menos"
    r"|unas?\s+\d+|unos\s+\d+|estimo|estimamos|creo que|probablemente|quiz[aá]s?"
    r"|approximately|roughly|around\s+\d+|about\s+\d+|nearly|almost|more or less"
    r"|i think|i believe|probably|perhaps|maybe)",
    re.IGNORECASE,
)


def _to_decimal(raw: str, notation: str) -> Decimal | None:
    clean = re.sub(r"[   ]", "", raw.strip())
    if notation == SPANISH:
        if "," in clean:
            clean = clean.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", clean):
            clean = clean.replace(".", "")
    else:
        clean = clean.replace(",", "")
    try:
        return Decimal(clean).normalize()
    except InvalidOperation:
        return None


def numbers_in(text: str, notation: str = SPANISH) -> set[Decimal]:
    """Every figure of a text written in the given notation, normalized to Decimal."""
    found: set[Decimal] = set()
    for raw in _NUMBER[notation].findall(text or ""):
        value = _to_decimal(raw, notation)
        if value is not None:
            found.add(value)
    return found


def foreign_figures(text: str, allowed: set[Decimal]) -> list[str]:
    """Figures of the text that do not come from the source (empty if it is clean).

    The text may be written in either notation; the most favourable reading wins.
    """
    readings = [sorted(numbers_in(text, notation) - allowed) for notation in (SPANISH, ENGLISH)]
    best = min(readings, key=len)
    return [format(n, "f") for n in best]


def format_number(value: Decimal | int | float, language: str = SPANISH) -> str:
    """77288.57 → «77 288,57» (Spanish, the format of the report itself) or «77,288.57»."""
    clean = Decimal(str(value)).normalize()
    if clean == clean.to_integral():
        clean = clean.quantize(Decimal(1))
    integer, _, decimals = format(clean, "f").partition(".")
    sign = "-" if integer.startswith("-") else ""
    digits = integer.lstrip("-")
    thousands, decimal_mark = (",", ".") if language == ENGLISH else (" ", ",")
    grouped = ""
    for i, d in enumerate(digits):
        if i > 0 and (len(digits) - i) % 3 == 0:
            grouped += thousands
        grouped += d
    return sign + grouped + (decimal_mark + decimals if decimals else "")


def vague_phrases(text: str) -> list[str]:
    """An exact figure presented as approximate no longer describes what was computed."""
    return [m.group(0) for m in _VAGUENESS.finditer(text or "")]
