"""Acceptance assertions against the real PDF.

If something here fails, the parser is not ready to be connected to anything.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from geoportal.reports.infrastructure.parser import WarningCode, template


# --------------------------------------------------------------------------
#  Template and general state
# --------------------------------------------------------------------------
def test_the_template_is_recognized(report):
    assert report.status == "READY"
    assert report.error_code is None
    assert report.template_version is not None
    assert report.template_version.startswith("tpl-")
    assert report.page_count == 6


def test_keeps_the_raw_text_as_a_safety_net(report):
    assert "Reporte de resultados" in report.raw_text
    assert "pro2c3e,s5a5d" in report.raw_text


# --------------------------------------------------------------------------
#  Flight
# --------------------------------------------------------------------------
def test_flight(report):
    f = report.flight
    assert f.flight_code == "parinari-z1-v4"
    assert f.zone == "z1"
    assert f.version == "v4"
    assert f.capture_date == date(2025, 12, 18)
    assert f.source_folder == "DJI_202512180846_012_parinari-z1-v4"


def test_generated_at(report):
    assert report.generated_at == datetime(2026, 5, 5, 23, 32, 32)


# --------------------------------------------------------------------------
#  Summary and global results
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "key, value",
    [
        ("total_images", 200),
        ("selected_images", 200),
        ("processed_images_ok", 154),
        ("failed_images", 46),
        ("pending_images", 0),
        ("selected_and_processed", 154),
        ("estimated_aguaje_trees", 2576),
        ("heatmap_images_used", 154),
    ],
)
def test_integer_facts(report, key, value):
    f = report.fact(key)
    assert f is not None, f"fact {key} is missing"
    assert f.numeric_value == Decimal(value)
    assert f.confidence == 1.0


@pytest.mark.parametrize(
    "key, value, unit",
    [
        ("heatmap_global_coverage_pct", "24.39", "%"),
        ("accumulated_aguajal_area_m2", "77288.57", "m²"),
        ("heatmap_aguajal_area_m2", "24651.57", "m²"),
        ("heatmap_covered_area_m2", "101055.29", "m²"),
        ("gsd_cm_px", "1.0100", "cm/px"),
        ("area_per_tree_m2", "30.00", "m²"),
        ("object_height_m", "30.00", "m"),
    ],
)
def test_decimal_facts_with_unit(report, key, value, unit):
    f = report.fact(key)
    assert f is not None, f"fact {key} is missing"
    assert f.numeric_value == Decimal(value)
    assert f.unit == unit
    assert f.confidence == 1.0


@pytest.mark.parametrize(
    "key, value",
    [("device", "GPU NVIDIA / CUDA"), ("processing_mode", "Ultrarrápido")],
)
def test_text_facts(report, key, value):
    f = report.fact(key)
    assert f.fact_value == value
    assert f.numeric_value is None
    assert f.confidence == 1.0


def test_the_18_expected_keys_are_present(report):
    assert [f.fact_key for f in report.summary_facts] == [f.key for f in template.FIELDS]
    assert len(report.summary_facts) == 18


# --------------------------------------------------------------------------
#  The corrupted field
# --------------------------------------------------------------------------
def test_the_corrupted_field_is_null_with_zero_confidence(report):
    f = report.fact("mean_coverage_pct")
    assert f is not None
    assert f.numeric_value is None, "a value must never be invented for this field"
    assert f.fact_value is None
    assert f.confidence == 0.0
    # The original is kept to reprocess it when the parser is fixed.
    assert f.raw_source_text == "pro2c3e,s5a5d %as"
    # The unit is known from the template even if the value cannot be read.
    assert f.unit == "%"


def test_the_corrupted_field_produces_a_warning(report):
    warnings = [
        w
        for w in report.warnings
        if w.code == WarningCode.UNREADABLE_FIELD
        and w.detail.get("fact_key") == "mean_coverage_pct"
    ]
    assert len(warnings) == 1
    assert warnings[0].message.code == "parser.fact-unreadable"


# --------------------------------------------------------------------------
#  Detail table
# --------------------------------------------------------------------------
def test_table_counts(report):
    assert len(report.image_results) == 200
    assert sum(1 for i in report.image_results if i.status == "OK") == 154
    assert sum(1 for i in report.image_results if i.status == "FAILED") == 46


def test_max_trees(report):
    best = max(
        (i for i in report.image_results if i.tree_count is not None),
        key=lambda i: i.tree_count,
    )
    assert best.tree_count == 45
    assert best.image_index == 162


# --- the ID is not derived from the file name -----------------------------
def test_indexes_are_the_ones_of_the_id_column(by_index):
    assert sorted(by_index) == list(range(200))
    assert by_index[0].filename == "DJI_20251218091628_0001_V.JPG"
    # 0002 does not exist: index 1 is file _0003_.
    assert by_index[1].filename == "DJI_20251218091629_0003_V.JPG"
    assert by_index[199].filename == "DJI_20251218092114_0201_V.JPG"


def test_row_0(by_index):
    r = by_index[0]
    assert r.status == "OK"
    assert r.is_selected is True
    assert r.coverage_pct == Decimal("8.36")
    assert r.area_m2 == Decimal("178.04")
    assert r.tree_count == 6
    assert (r.lat, r.lon) == (Decimal("-4.611699"), Decimal("-74.492009"))


def test_row_1(by_index):
    r = by_index[1]
    assert r.status == "OK"
    assert r.coverage_pct == Decimal("7.48")
    assert r.area_m2 == Decimal("159.34")
    assert r.tree_count == 5


def test_row_162_the_maximum(by_index):
    r = by_index[162]
    assert r.filename == "DJI_20251218092017_0164_V.JPG"
    assert r.status == "OK"
    assert r.coverage_pct == Decimal("63.63")
    # «1 355,86 m²» with a thousands space.
    assert r.area_m2 == Decimal("1355.86")
    assert r.tree_count == 45
    assert (r.lat, r.lon) == (Decimal("-4.614531"), Decimal("-74.493067"))


# --- FAILED rows go to NULL, never to 0 -----------------------------------
def test_row_122_failed(by_index):
    r = by_index[122]
    assert r.filename == "DJI_20251218091921_0124_V.JPG"
    assert r.status == "FAILED"
    assert r.coverage_pct is None
    assert r.area_m2 is None
    assert r.tree_count is None
    # The coordinate DOES come, and it shows on the map where it failed.
    assert (r.lat, r.lon) == (Decimal("-4.615658"), Decimal("-74.492553"))


def test_row_199_failed(by_index):
    r = by_index[199]
    assert r.status == "FAILED"
    assert r.coverage_pct is None
    assert r.area_m2 is None
    assert r.tree_count is None
    assert (r.lat, r.lon) == (Decimal("-4.612387"), Decimal("-74.493488"))


def test_no_failed_row_brings_zeros(report):
    """The error this suite exists to prevent.

    A 0 instead of NULL corrupts every area sum and every tree count, and does so
    without any query looking wrong.
    """
    for r in (i for i in report.image_results if i.status == "FAILED"):
        assert r.coverage_pct is None, f"row {r.image_index}"
        assert r.area_m2 is None, f"row {r.image_index}"
        assert r.tree_count is None, f"row {r.image_index}"


def test_every_ok_row_brings_the_three_measurements(report):
    for r in (i for i in report.image_results if i.status == "OK"):
        assert r.coverage_pct is not None, f"row {r.image_index}"
        assert r.area_m2 is not None, f"row {r.image_index}"
        assert r.tree_count is not None, f"row {r.image_index}"


def test_every_row_has_a_coordinate(report):
    """Including the failed ones: 200 points on the map, not 154."""
    assert [i.image_index for i in report.image_results if i.lat is None] == []


def test_the_coordinates_fall_in_loreto(report):
    """Geographic sanity: Parinari, Loreto (Peru). It catches swapped lat/lon."""
    for r in report.image_results:
        assert -5.0 < float(r.lat) < -4.0, f"row {r.image_index}"
        assert -75.0 < float(r.lon) < -74.0, f"row {r.image_index}"


# --- the repeated header ---------------------------------------------------
def test_the_repeated_header_does_not_slip_in_as_a_row(report):
    """It appears 6 times (once per page). If it slipped in, there would be more than 200 rows."""
    assert len(report.image_results) == 200
    assert not any(
        i.filename.startswith("Archivo") or i.status not in ("OK", "FAILED", "PENDING")
        for i in report.image_results
    )


# --------------------------------------------------------------------------
#  Assets
# --------------------------------------------------------------------------
def test_assets(report):
    assert {a.asset_type: a.filename for a in report.assets} == {
        "heatmap_visual": "heatmap_cobertura_visual.png",
        "coverage_raster": "heatmap_cobertura_pct.tif",
        "kml": "heatmap_cobertura.kml",
        "kmz": "heatmap_cobertura.kmz",
    }


# --------------------------------------------------------------------------
#  Cross consistency
# --------------------------------------------------------------------------
def test_the_fixture_is_internally_consistent(report):
    """The summary and the table count the same, and the dates agree.

    With this PDF the only legitimate warning is the corrupted field.
    """
    unexpected = [w for w in report.warnings if w.code != WarningCode.UNREADABLE_FIELD]
    assert unexpected == [], f"unexpected warnings: {unexpected}"
    assert len(report.warnings) == 1
