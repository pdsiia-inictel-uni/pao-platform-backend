"""Normalization of the Spanish number format of the report."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

THOUSANDS_SPACES = (
    " "  # regular space - the one this generator uses
    " "  # NO-BREAK SPACE
    " "  # NARROW NO-BREAK SPACE - the one recommended by the SI
    " "  # THIN SPACE
    " "  # FIGURE SPACE
)

_SEP = f"[{THOUSANDS_SPACES}]"

# Deliberately STRICT.
_NUMBER = re.compile(
    rf"""^[+-]?(?:
            \d{{1,3}}(?:{_SEP}\d{{3}})+   # with thousands separator: 77 288
          | \d+                           # without it: 154, 2576
        )
        (?:,\d+)?$""",
    re.VERBOSE,
)


def parse_decimal(text: str | None) -> Decimal | None:
    """Turns «1 355,86» into Decimal('1355.86'). `None` if it is not a clean number."""
    if text is None:
        return None
    clean = text.strip()
    if not clean or not _NUMBER.match(clean):
        return None
    for space in THOUSANDS_SPACES:
        clean = clean.replace(space, "")
    try:
        return Decimal(clean.replace(",", "."))
    except InvalidOperation:  # pragma: no cover — the regex already prevents it
        return None


def parse_integer(text: str | None) -> int | None:
    """Turns «2 576» into 2576."""
    value = parse_decimal(text)
    if value is None or value != value.to_integral_value():
        return None
    return int(value)


# Latitude and longitude in one cell: «-4,614531, -74,493067».
_GPS = re.compile(
    rf"^([+-]?\d+,\d+){_SEP}*,{_SEP}*([+-]?\d+,\d+)$"
)


def parse_gps(text: str | None) -> tuple[Decimal, Decimal] | None:
    """Returns (lat, lon) or None if the cell is not a pair of coordinates."""
    if text is None:
        return None
    m = _GPS.match(text.strip())
    if not m:
        return None
    lat = parse_decimal(m.group(1))
    lon = parse_decimal(m.group(2))
    if lat is None or lon is None:  # pragma: no cover — the regex already prevents it
        return None
    return lat, lon
