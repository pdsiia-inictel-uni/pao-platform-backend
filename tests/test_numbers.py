"""The Spanish number format of the report and, above all, what must NOT be accepted."""

from __future__ import annotations

from decimal import Decimal

import pytest

from geoportal.reports.infrastructure.parser.numbers import parse_decimal, parse_gps, parse_integer


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1 355,86", Decimal("1355.86")),
        ("77 288,57", Decimal("77288.57")),
        ("101 055,29", Decimal("101055.29")),
        ("24,39", Decimal("24.39")),
        ("1,0100", Decimal("1.0100")),
        ("30,00", Decimal("30.00")),
        ("2 576", Decimal("2576")),
        ("154", Decimal("154")),
        ("0", Decimal("0")),
        ("-4,611699", Decimal("-4.611699")),
        ("  8,36  ", Decimal("8.36")),
        # Non ASCII thousands separator: the generator could change the space
        # without changing the template.
        ("77 288,57", Decimal("77288.57")),  # NO-BREAK SPACE
        ("77 288,57", Decimal("77288.57")),  # NARROW NO-BREAK SPACE
    ],
)
def test_accepts_the_format_of_the_report(text, expected):
    assert parse_decimal(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        # The real corrupted field of the fixture. It is THE reason this parser is
        # strict: a tolerant regex would get a plausible «23,55» out of it.
        "pro2c3e,s5a5d %as",
        "pro2c3e,s5a5d",
        "-",  # «could not be measured»
        "",
        "   ",
        None,
        "N/A",
        "1.355,86",  # dot thousands: NOT the format of this document
        "1,355.86",  # English format
        "1 55,86",  # badly formed thousands group
        "12,3,4",  # two decimal commas
        "abc",
        "8,36 %",  # the unit must have been removed before
    ],
)
def test_rejects_everything_else(text):
    assert parse_decimal(text) is None


def test_integer_rejects_values_with_decimals():
    """Truncating «2 576,5» to 2576 would hide that the integer column assumption failed."""
    assert parse_integer("2 576") == 2576
    assert parse_integer("2 576,0") == 2576
    assert parse_integer("2 576,5") is None


def test_gps_with_three_commas():
    """The cell brings two decimal commas and a separator one: split(',') does not work."""
    assert parse_gps("-4,614531, -74,493067") == (Decimal("-4.614531"), Decimal("-74.493067"))
    assert parse_gps("-4,611699, -74,492009") == (Decimal("-4.611699"), Decimal("-74.492009"))


@pytest.mark.parametrize(
    "text",
    ["-", "", None, "-4,614531", "-4,614531, -74,493067, 12", "a, b", "-4.614531, -74.493067"],
)
def test_gps_rejects_cells_that_are_not_a_pair(text):
    assert parse_gps(text) is None
