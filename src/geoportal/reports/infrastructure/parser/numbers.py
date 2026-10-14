"""Normalization of the Spanish number format of the report.

The document writes numbers as «1 355,86» and «2 576»: decimal comma and space
as thousands separator. This module turns them into `Decimal`/`int` or returns
`None`. It never returns an approximate value or «the closest thing»: a badly
rebuilt number is indistinguishable from a correct one downstream.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# Which Unicode space the generator uses to separate thousands depends on its
# typesetting engine, and we do not control it. Every space a typesetter can emit
# is accepted: treating a U+00A0 as an unknown character would turn «77 288,57»
# into an unreadable field when nothing was really wrong.
THOUSANDS_SPACES = (
    " "  # regular space - the one this generator uses
    " "  # NO-BREAK SPACE
    " "  # NARROW NO-BREAK SPACE - the one recommended by the SI
    " "  # THIN SPACE
    " "  # FIGURE SPACE
)

_SEP = f"[{THOUSANDS_SPACES}]"

# Deliberately STRICT. Only digits, well placed thousands separators and a single
# decimal comma.
#
# It is the line between «1 355,86» and «pro2c3e,s5a5d». The temptation here is
# to write a tolerant pattern that «rescues» the digits of a dirty string; that is
# exactly what produces a plausible number out of garbage, and the requirement is
# the opposite: without confidence, NULL.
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
    """Turns «2 576» into 2576. `None` if it is not a clean integer.

    A value with a decimal part is rejected instead of truncated: if the report
    brings «2 576,5» trees, the assumption that the column is an integer no
    longer holds and truncating would hide it.
    """
    value = parse_decimal(text)
    if value is None or value != value.to_integral_value():
        return None
    return int(value)


# Latitude and longitude in one cell: «-4,614531, -74,493067». There are THREE
# commas in the string (two decimal ones and a separator), so `split(",")` gives
# four pieces and not two. The ^...$ anchor forces the whole cell to fit.
_GPS = re.compile(
    rf"^([+-]?\d+,\d+){_SEP}*,{_SEP}*([+-]?\d+,\d+)$"
)


def parse_gps(text: str | None) -> tuple[Decimal, Decimal] | None:
    """Returns (lat, lon) or `None` if the cell is not a pair of coordinates.

    It does not validate the geographic range: that belongs to the domain, not
    to the format. Here it is only decided whether the cell says a pair of
    numbers or not.
    """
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
