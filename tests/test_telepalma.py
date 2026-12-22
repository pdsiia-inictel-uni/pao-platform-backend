"""Telepalma report: the data embedded in the PDF, its validation and what the chat indexes."""

from __future__ import annotations

import copy
import json
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from geoportal.knowledge.domain.model.fragments import Fact, ImageRow, ReportKind, ReportToIndex
from geoportal.knowledge.domain.services import build_fragments
from geoportal.reports.domain.model.value_objects import PALM_SPECIES
from geoportal.reports.domain.services import palm_mismatch
from geoportal.reports.infrastructure.parser import ErrorCode, parse, telepalma
from geoportal.shared.infrastructure.i18n import RequestTranslator, _catalog

from .conftest import TELEPALMA

PALMS = {"palms_total": 90, "palms_huasai": 41, "palms_ungurahui": 38, "palms_aguaje": 11}


def _pdf(tmp_path: Path, content: bytes, name: str = telepalma.ATTACHMENT_NAME, pages: int = 6) -> Path:
    document = pdfium.PdfDocument.new()
    for _ in range(pages):
        document.new_page(200, 200)
    document.new_attachment(name).set_data(content)
    path = tmp_path / "report.pdf"
    document.save(str(path))
    document.close()
    return path


@pytest.fixture(scope="module")
def real():
    return parse(TELEPALMA)


@pytest.fixture
def data(real) -> dict:
    return copy.deepcopy(json.loads(real.raw_text))


def _parse(tmp_path, data):
    return parse(_pdf(tmp_path, json.dumps(data).encode()))


# --- the real report -----------------------------------------------------------------------
def test_the_real_report_is_read_exactly(real):
    assert real.status == "READY", real.error_message
    assert real.template_version == "telepalma-1" and real.page_count == 6
    f = real.flight
    assert (f.flight_code, f.zone, f.version) == ("prueba-z1-v1", "z1", "v1")
    assert str(f.capture_date) == "2025-12-11"
    assert {k: int(real.fact(k).numeric_value) for k in PALMS} == PALMS
    assert real.fact("flight_altitude_m").numeric_value == Decimal("70.0")
    assert len(real.image_results) == 16 and real.skipped_images == 2
    assert all(i.coverage_pct is None and i.area_m2 is None for i in real.image_results)
    assert not real.warnings


def test_the_published_data_has_no_local_paths(real):
    assert "Users" not in real.raw_text and ":\\" not in real.raw_text and ":/" not in real.raw_text


def test_the_aguajal_report_is_still_read_as_before(report):
    assert report.status == "READY" and report.template_version.startswith("tpl-")
    assert not telepalma.is_telepalma(report.template_version)


# --- what is not accepted --------------------------------------------------------------------
def _set(path: str, value):
    def change(d):
        *parents, last = path.split(".")
        for p in parents:
            d = d[int(p) if p.isdigit() else p]
        d[last] = value
    return change


@pytest.mark.parametrize("change", [
    _set("inventory.total", 91),
    _set("inventory.total", "90"),
    _set("inventory.total", -1),
    _set("inventory.species.0.key", "coco"),
    _set("inventory.species.1.key", "huasai"),
    _set("inventory.species", []),
    _set("photos.total", 17),
    _set("photos.processed", 15),
    _set("photo_results.1.id", 1),
    _set("photo_results.0.palms", 91),
    _set("photo_results.0.lat", 91.0),
    _set("photo_results.0.lon", None),
    _set("photo_results.0.file", "a\x00b.JPG"),
    _set("flight.code", "../../etc"),
    _set("flight.folder", "x" * 256),
    _set("flight.captured_on", "2025-13-40"),
    _set("flight.crs", "<script>"),
    _set("generated_at", "2025-12-11T10:00:00"),
    _set("pages.map", 7),
    _set("pages.map", 0),
    lambda d: d.pop("inventory"),
    lambda d: d["photo_results"].pop(),
])
def test_incomplete_or_contradictory_data_registers_nothing(tmp_path, data, change):
    change(data)
    r = _parse(tmp_path, data)
    assert r.status == "FAILED" and r.error_code == ErrorCode.INVALID_DATA and r.error_message
    assert r.flight is None and r.summary_facts == [] and r.image_results == []


@pytest.mark.parametrize("content", [
    b"", b"{", b"[]", b"null", b"\xff\xfe", b'{"schema": "other"}', b"[" * 100_000,
], ids=["empty", "cut", "list", "null", "not-utf8", "other-schema", "nested"])
def test_an_attachment_that_is_not_the_contract(tmp_path, content):
    r = parse(_pdf(tmp_path, content))
    assert r.status == "FAILED" and r.error_code == ErrorCode.INVALID_DATA


def test_not_a_number_is_rejected(tmp_path, data):
    data["flight"]["area_ha"] = float("nan")
    assert _parse(tmp_path, data).error_code == ErrorCode.INVALID_DATA


def test_a_newer_version_is_explained(tmp_path, data):
    data["version"] = 2
    r = _parse(tmp_path, data)
    assert r.error_code == ErrorCode.UNSUPPORTED_VERSION and r.error_message == "2"


def test_an_oversized_attachment_is_not_read(tmp_path, monkeypatch, data):
    monkeypatch.setattr(telepalma, "MAX_BYTES", 100)
    r = _parse(tmp_path, data)
    assert r.error_code == ErrorCode.INVALID_DATA and "too large" in r.error_message


def test_a_pdf_with_another_attachment_is_not_a_telepalma_report(tmp_path):
    r = parse(_pdf(tmp_path, b"{}", name="notes.json"))
    assert r.error_code == ErrorCode.UNKNOWN_TEMPLATE


def test_unknown_keys_are_ignored_and_missing_measures_are_not_invented(tmp_path, data):
    data["new_key"] = 1
    data["flight"]["area_ha"] = None
    r = _parse(tmp_path, data)
    assert r.status == "READY"
    assert r.fact("photographed_area_ha") is None and r.fact("palms_per_ha") is None


# --- PDF against KML -------------------------------------------------------------------------
REPORT = {"huasai": 41, "ungurahui": 38, "aguaje": 11}


@pytest.mark.parametrize("layer", [
    {"Huasaí": 41, "Ungurahui": 38, "Aguaje": 11},
    {"HUASAI": 41, "ungurahui": 38, "Aguaje": 11},
    {},  # a KML that is not of Telepalma
])
def test_matching_files_raise_no_warning(layer):
    assert palm_mismatch(REPORT, layer) is None


def test_a_species_without_palms_is_not_in_the_kml():
    assert palm_mismatch({**REPORT, "aguaje": 0}, {"Huasaí": 41, "Ungurahui": 38}) is None


def test_a_kml_of_another_flight_is_warned():
    m = palm_mismatch(REPORT, {"Huasaí": 40, "Aguaje": 11})
    assert m.code == "report.warning.palms-mismatch"
    assert m.params["report"] == "Huasaí: 41, Ungurahui: 38, Aguaje: 11"
    assert m.params["layer"] == "Huasaí: 40, Ungurahui: 0, Aguaje: 11"


# --- what the chat finds ---------------------------------------------------------------------
@pytest.fixture(scope="module")
def fragments(real):
    f, pages = real.flight, telepalma.pages_of(real.raw_text)
    return build_fragments(ReportToIndex(
        flight_code=f.flight_code, zone=f.zone, version=f.version, captured_on=f.capture_date,
        source_folder=f.source_folder, generated_at=real.generated_at, file_name="informe_vuelo.pdf",
        pages=[""] * real.page_count, kind=ReportKind.TELEPALMA, page_of=pages,
        facts=[Fact(s.fact_key, telepalma.SECTION_OF[s.fact_key], s.fact_value, s.numeric_value, s.unit,
                    True, s.raw_source_text, pages.get(telepalma.PAGE_OF[s.fact_key]))
               for s in real.summary_facts],
        images=[ImageRow(i.image_index, i.filename, True, i.status, None, None, i.tree_count,
                         float(i.lat), float(i.lon)) for i in real.image_results],
    ), RequestTranslator("es"))


def test_the_inventory_is_one_fragment_with_its_page(fragments):
    inventory = next(f for f in fragments if f.title == "Inventario de palmeras por especie")
    assert "Huasaí (Euterpe precatoria): 41 palmeras; Ungurahui (Oenocarpus bataua): 38 palmeras; " \
           "Aguaje (Mauritia flexuosa): 11 palmeras. Total del vuelo: 90 palmeras" in inventory.text
    assert inventory.page == 1


def test_each_heat_map_cites_its_page(fragments):
    pages = [f.page for f in fragments if f.title.startswith("Mapa de calor")]
    assert len(pages) == len(PALM_SPECIES) and all(p and p > 1 for p in pages)


def test_the_counts_per_photo_are_never_added_up(fragments, real):
    added = str(sum(i.tree_count for i in real.image_results))
    assert int(added) > 90
    assert not any(added in f.text for f in fragments if f.kind != "IMAGE")
    assert not any("aguajal" in f.text.lower() for f in fragments)


def test_the_pages_are_not_indexed(fragments):
    assert {f.kind for f in fragments} == {"FLIGHT", "SUMMARY", "IMAGE"}


def test_every_figure_has_its_label_in_both_languages():
    for language in ("en", "es"):
        catalog = _catalog(language)
        assert all(f"fact.{f.key}" in catalog for f in telepalma.FIELDS)
        assert all(f"species.{key}" in catalog for key in PALM_SPECIES)
