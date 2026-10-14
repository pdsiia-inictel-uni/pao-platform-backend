"""Cases of the detail table that the current fixture does not contain.

The real PDF brings no `Pendiente` row, no `Usar = No` and no missing coordinate.
Those branches exist in the schema, so they are tested here on hand built lines
— not to inflate coverage, but because the second real PDF may bring them and we
do not want to find out in production.
"""

from __future__ import annotations

from decimal import Decimal

from geoportal.reports.infrastructure.parser import WarningCode, template
from geoportal.reports.infrastructure.parser.parser import _Collector, _extract_images


def extract(*lines: str):
    collector = _Collector()
    return _extract_images(list(lines), collector), collector.warnings


def test_pending_row():
    rows, warnings = extract("7 DJI_20251218091628_0008_V.JPG Sí Pendiente - - - -")
    assert len(rows) == 1
    r = rows[0]
    assert r.status == "PENDING"
    assert (r.coverage_pct, r.area_m2, r.tree_count) == (None, None, None)
    assert (r.lat, r.lon) == (None, None)
    assert warnings == []


def test_not_selected():
    rows, _ = extract("3 DJI_20251218091628_0004_V.JPG No OK 1,00 % 2,00 m² 1 -4,6, -74,4")
    assert rows[0].is_selected is False


def test_ok_row_without_coordinate_keeps_the_measurements():
    rows, warnings = extract("9 DJI_20251218091628_0010_V.JPG Sí OK 5,00 % 10,00 m² 2 -")
    r = rows[0]
    assert r.coverage_pct == Decimal("5.00")
    assert (r.lat, r.lon) == (None, None)
    assert warnings == []  # «-» is a declared absence, not an unreadable coordinate


def test_corrupted_coordinate_warns_and_invents_nothing():
    rows, warnings = extract("9 DJI_20251218091628_0010_V.JPG Sí OK 5,00 % 10,00 m² 2 xx, yy")
    assert (rows[0].lat, rows[0].lon) == (None, None)
    assert [w.code for w in warnings] == [WarningCode.UNREADABLE_GPS]


def test_corrupted_measurement_in_an_ok_row_goes_to_null():
    rows, warnings = extract(
        "9 DJI_20251218091628_0010_V.JPG Sí OK 5a,b0 % 10,00 m² 2 -4,6, -74,4"
    )
    assert rows[0].coverage_pct is None
    assert rows[0].area_m2 == Decimal("10.00")  # the others survive
    assert [w.code for w in warnings] == [WarningCode.UNREADABLE_FIELD]


def test_the_header_is_dropped_even_if_repeated():
    rows, warnings = extract(
        template.TABLE_HEADER,
        "0 DJI_20251218091628_0001_V.JPG Sí OK 1,00 % 2,00 m² 1 -4,6, -74,4",
        template.TABLE_HEADER,
        "1 DJI_20251218091629_0003_V.JPG Sí Fallo - - - -4,6, -74,4",
        template.TABLE_HEADER,
    )
    assert [r.image_index for r in rows] == [0, 1]
    assert rows[1].status == "FAILED"
    assert warnings == []


def test_rows_are_sorted_by_index_not_by_appearance():
    rows, _ = extract(
        "5 DJI_20251218091628_0006_V.JPG Sí OK 1,00 % 2,00 m² 1 -4,6, -74,4",
        "2 DJI_20251218091628_0003_V.JPG Sí OK 1,00 % 2,00 m² 1 -4,6, -74,4",
    )
    assert [r.image_index for r in rows] == [2, 5]


def test_a_repeated_index_does_not_duplicate_the_row():
    rows, warnings = extract(
        "5 DJI_20251218091628_0006_V.JPG Sí OK 1,00 % 2,00 m² 1 -4,6, -74,4",
        "5 DJI_20251218091628_0099_V.JPG Sí OK 9,00 % 9,00 m² 9 -4,6, -74,4",
    )
    assert len(rows) == 1
    assert rows[0].filename == "DJI_20251218091628_0006_V.JPG"
    assert [w.code for w in warnings] == [WarningCode.UNRECOGNIZED_ROW]


def test_a_different_unit_is_not_stored_silently():
    """If the issuer changed m² to hectares, the row must be rejected, not stored
    with the number in the wrong field."""
    rows, warnings = extract("9 DJI_20251218091628_0010_V.JPG Sí OK 5,00 % 10,00 ha 2 -4,6, -74,4")
    assert rows == []
    assert [w.code for w in warnings] == [WarningCode.UNRECOGNIZED_ROW]
