"""Does the parser generalize, or is it fitted to the only PDF we have seen?

There is no second real PDF of another flight: only `reporte_resultados.pdf`
exists. This suite is as close as one can get without it, and it is worth knowing
where it falls short.

What it DOES prove: that nothing is tied to the fixture. Another flight, another
zone, another date, another number of rows (317 instead of 200), other values,
and corrupted fields in different places. If the parser had memorized something
of the original document —a count, an order, a position— this uncovers it.

What it CANNOT prove: that the issuing software does not vary something we did
not think of imitating. Only a real PDF closes that risk, and until then the
template detection is the net that contains it: on any deviation, it fails
instead of extracting halfway.
"""

from __future__ import annotations

import random
from decimal import Decimal

import pytest

from geoportal.reports.infrastructure.parser import WarningCode, parse, template

from .test_consistency import _one_page_pdf


def _synthetic_report(
    *,
    folder: str,
    rows: list[tuple[int, str, str, str]],
    totals: dict[str, int],
    values: dict[str, str],
) -> list[str]:
    """A complete report with the EXACT template and different content."""
    lines = [
        "Reporte de resultados - Aguajales",
        "Generado: 2026-07-14 08:15:00",
        template.SECTION_TITLES[0],
        f"{template.IMAGE_FOLDER_LABEL} D:/vuelos/{folder}",
        template.SECTION_TITLES[1],
    ]
    for f in template.SECTION_2:
        lines.append(f"{f.pdf_label} {totals.get(f.key, 0)}")

    lines.append(template.SECTION_TITLES[2])
    for f in template.SECTION_3:
        value = values.get(f.key, "1")
        lines.append(f"{f.pdf_label} {value}{(' ' + f.unit) if f.unit else ''}")

    lines.append(template.SECTION_TITLES[3])
    for f in template.SECTION_4:
        value = values.get(f.key, "1")
        lines.append(f"{f.pdf_label} {value}{(' ' + f.unit) if f.unit else ''}")

    lines.append(template.SECTION_TITLES[4])
    for i, (index, file, status, rest) in enumerate(rows):
        # The header repeats every 40 rows, imitating the page break of the real document.
        if i % 40 == 0:
            lines.append(template.TABLE_HEADER)
        lines.append(f"{index} {file} S\u00ed {status} {rest}")

    lines += [
        template.SECTION_TITLES[5],
        "Heatmap visual otro_heatmap.png",
        "Raster de cobertura otro_raster.tif",
        "KML otro.kml",
        "KMZ otro.kmz",
    ]
    return lines


def _spanish(value: Decimal) -> str:
    return f"{value:,.2f}".replace(",", "\u0000").replace(".", ",").replace("\u0000", " ")


@pytest.fixture(scope="module")
def other_flight(tmp_path_factory):
    """317 images, 249 OK and 68 failed, in another zone and on another date."""
    rng = random.Random(20260714)
    rows: list[tuple[int, str, str, str]] = []
    total_area = Decimal(0)
    max_trees = (0, -1)

    # The indexes JUMP with respect to the file number, as in the original (there
    # index 1 was file _0003_). If the parser deduced the index from the name
    # instead of reading the column, this would uncover it.
    file_number = 7
    for index in range(317):
        file_number += rng.choice([1, 1, 1, 2, 3])
        file = f"DJI_20260714{index % 60:02d}{index % 50:02d}{index % 40:02d}_{file_number:04d}_V.JPG"

        if index % 7 == 3:  # 68 failed
            rows.append((index, file, "Fallo", "- - - -3,912345, -73,101112"))
            continue

        coverage = Decimal(rng.randrange(50, 9500)) / 100
        area = (coverage * Decimal("21.3")).quantize(Decimal("0.01"))
        trees = int(area / 30)
        total_area += area
        if trees > max_trees[0]:
            max_trees = (trees, index)

        rows.append((
            index, file, "OK",
            f"{coverage:.2f}".replace(".", ",") + f" % {_spanish(area)} m\u00b2 {trees} "
            f"-3,9{index:05d}, -73,1{index:05d}",
        ))

    ok = sum(1 for r in rows if r[2] == "OK")
    failed = sum(1 for r in rows if r[2] == "Fallo")

    lines = _synthetic_report(
        folder="DJI_202607140815_044_yanayacu-z3-v2",
        rows=rows,
        totals={
            "total_images": 317,
            "selected_images": 317,
            "processed_images_ok": ok,
            "failed_images": failed,
            "pending_images": 0,
            "selected_and_processed": ok,
        },
        values={
            # Corrupted field in ANOTHER place: here it is the GSD, not the mean coverage.
            "gsd_cm_px": "0x,y8z7w",
            "mean_coverage_pct": "31,08",
            "accumulated_aguajal_area_m2": _spanish(total_area),
            "estimated_aguaje_trees": "9 431",
            "device": "CPU Intel / OpenVINO",
            "processing_mode": "Preciso",
        },
    )

    path = tmp_path_factory.mktemp("other") / "yanayacu.pdf"
    path.write_bytes(_one_page_pdf(lines))
    return {"report": parse(path), "ok": ok, "failed": failed, "area": total_area,
            "max_trees": max_trees}


# --------------------------------------------------------------------------
def test_the_template_is_recognized_and_its_fingerprint_is_the_same(other_flight):
    """The fingerprint is of the STRUCTURE, not of the values: two flights of the
    same issuer must share `template_version`. If it depended on the content,
    every flight would look like a new template and the alarm would always fire."""
    r = other_flight["report"]
    assert r.status == "READY", r.error_message
    assert r.template_version is not None

    from .conftest import PARINARI_V4
    assert r.template_version == parse(PARINARI_V4).template_version


def test_the_flight_is_extracted_from_another_folder(other_flight):
    f = other_flight["report"].flight
    assert f.flight_code == "yanayacu-z3-v2"
    assert f.zone == "z3"
    assert f.version == "v2"
    assert str(f.capture_date) == "2026-07-14"


def test_reads_317_rows_and_not_200(other_flight):
    """The count of the fixture is not embedded anywhere."""
    r = other_flight["report"]
    assert len(r.image_results) == 317
    assert sum(1 for i in r.image_results if i.status == "OK") == other_flight["ok"]
    assert sum(1 for i in r.image_results if i.status == "FAILED") == other_flight["failed"]


def test_drops_the_eight_repeated_headers(other_flight):
    """This document repeats the header every 40 rows: eight times, not six. If
    dropping it depended on the page count of the fixture, rows would be left over."""
    indexes = [i.image_index for i in other_flight["report"].image_results]
    assert indexes == list(range(317))


def test_indexes_are_not_derived_from_the_file_name(other_flight):
    """Here the jumps are random and larger than in the fixture."""
    rows = other_flight["report"].image_results
    numbers = [int(r.filename.split("_")[2]) for r in rows]
    assert numbers != [r.image_index for r in rows]
    assert numbers[-1] > 317  # the files run well ahead of the indexes


def test_the_areas_add_up_to_what_section_3_declares(other_flight):
    """The same cross check that matches to the cent in the real fixture, on
    completely different figures."""
    r = other_flight["report"]
    added = sum(i.area_m2 for i in r.image_results if i.area_m2 is not None)
    assert added == other_flight["area"]
    assert r.fact("accumulated_aguajal_area_m2").numeric_value == other_flight["area"]


def test_the_tree_maximum_is_the_one_of_this_flight(other_flight):
    trees, index = other_flight["max_trees"]
    best = max(
        (i for i in other_flight["report"].image_results if i.tree_count is not None),
        key=lambda i: i.tree_count,
    )
    assert (best.tree_count, best.image_index) == (trees, index)


def test_a_corrupted_field_IN_ANOTHER_PLACE_is_also_detected(other_flight):
    """In the fixture the broken field is «mean coverage». Here it is the GSD.

    It proves the treatment of the unreadable value is general and not a patch
    for the concrete case that appeared first.
    """
    r = other_flight["report"]

    gsd = r.fact("gsd_cm_px")
    assert gsd.numeric_value is None
    assert gsd.confidence == 0.0
    assert gsd.raw_source_text.startswith("0x,y8z7w")
    assert gsd.unit == "cm/px"

    # And the mean coverage, which does arrive fine here, is read without problem.
    assert r.fact("mean_coverage_pct").numeric_value == Decimal("31.08")
    assert r.fact("mean_coverage_pct").confidence == 1.0


def test_the_68_failed_still_go_to_null_with_their_coordinate(other_flight):
    failed = [i for i in other_flight["report"].image_results if i.status == "FAILED"]
    assert len(failed) == other_flight["failed"]
    for f in failed:
        assert (f.coverage_pct, f.area_m2, f.tree_count) == (None, None, None)
        assert f.lat is not None and f.lon is not None


def test_the_assets_are_the_ones_of_this_report(other_flight):
    assert {a.asset_type: a.filename for a in other_flight["report"].assets} == {
        "heatmap_visual": "otro_heatmap.png",
        "coverage_raster": "otro_raster.tif",
        "kml": "otro.kml",
        "kmz": "otro.kmz",
    }


def test_the_only_warning_is_the_corrupted_field(other_flight):
    """The declared counts match the counted ones and the dates agree, so no
    invented inconsistency must appear."""
    codes = [w.code for w in other_flight["report"].warnings]
    assert codes == [WarningCode.UNREADABLE_FIELD]
