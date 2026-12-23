"""Flight report of Telepalma: reading, validation, match with the KML and what the chat indexes."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from geoportal.reports.domain.exceptions import ReportRejected
from geoportal.reports.domain.model.value_objects import PALM_SPECIES
from geoportal.reports.domain.services import palm_mismatch
from geoportal.reports.infrastructure.telepalma_report import FIELDS, TelepalmaReportReader
from geoportal.shared.infrastructure.i18n import _catalog

from .conftest import REPORT


@pytest.fixture
def data() -> dict:
    return json.loads(REPORT.read_bytes())


def _read(data):
    return TelepalmaReportReader().read(data if isinstance(data, bytes) else json.dumps(data).encode())


def _rejection(data) -> ReportRejected:
    with pytest.raises(ReportRejected) as error:
        _read(data)
    return error.value


# --- the real report -----------------------------------------------------------------------
def test_the_real_report_is_read_exactly(report):
    assert report.format_version == "telepalma-2"
    assert (report.flight_code, report.zone, report.version) == ("prueba-z1-v1", "z1", "v1")
    assert str(report.captured_on) == "2025-12-11"
    assert report.palms == {"huasai": 41, "ungurahui": 38, "aguaje": 11}
    facts = {f.key: f for f in report.facts}
    assert facts["palms_total"].number == 90
    assert facts["flight_altitude_m"].number == Decimal("70.0")
    assert len(report.photos) == 16 and report.photos_total == 18


def test_the_published_data_has_no_local_paths(report):
    text = report.source_text
    assert "Users" not in text and ":\\" not in text and ":/" not in text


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
    _set("flight.area_ha", float("nan")),
    _set("generated_at", "2025-12-11T10:00:00"),
    lambda d: d.pop("inventory"),
    lambda d: d["photo_results"].pop(),
])
def test_incomplete_or_contradictory_data_is_rejected(data, change):
    change(data)
    error = _rejection(data)
    assert error.code == "report.invalid-data" and error.params["detail"]


@pytest.mark.parametrize("content,code", [
    (b"{", "report.not-json"), (b"\xff\xfe", "report.not-json"), (b"<kml/>", "report.not-json"),
    (b"[" * 100_000, "report.not-json"),
    (b"[]", "report.unknown-format"), (b"null", "report.unknown-format"),
    (b'{"schema": "other"}', "report.unknown-format"),
], ids=["cut", "not-utf8", "kml", "nested", "list", "null", "other-schema"])
def test_other_files_say_what_to_upload(content, code):
    assert _rejection(content).code == code


@pytest.mark.parametrize("version", [1, 3, "2", None])
def test_another_version_is_explained(data, version):
    data["version"] = version
    error = _rejection(data)
    assert error.code == "report.unsupported-version" and error.params["version"] == str(version)


def test_unknown_keys_are_ignored_and_missing_measures_are_not_invented(data):
    data["new_key"] = 1
    data["flight"]["area_ha"] = None
    keys = {f.key for f in _read(data).facts}
    assert "palms_total" in keys and not {"photographed_area_ha", "palms_per_ha"} & keys


def test_a_byte_order_mark_does_not_matter(report):
    assert _read(b"\xef\xbb\xbf" + REPORT.read_bytes()) == report


# --- report against KML -------------------------------------------------------------------------
COUNTED = {"huasai": 41, "ungurahui": 38, "aguaje": 11}


@pytest.mark.parametrize("layer", [
    {"Huasaí": 41, "Ungurahui": 38, "Aguaje": 11},
    {"HUASAI": 41, "ungurahui": 38, "Aguaje": 11},
    {},  # a KML that is not of Telepalma
])
def test_matching_files_raise_no_warning(layer):
    assert palm_mismatch(COUNTED, layer) is None


def test_a_species_without_palms_is_not_in_the_kml():
    assert palm_mismatch({**COUNTED, "aguaje": 0}, {"Huasaí": 41, "Ungurahui": 38}) is None


def test_a_kml_of_another_flight_is_warned():
    m = palm_mismatch(COUNTED, {"Huasaí": 40, "Aguaje": 11})
    assert m.code == "report.warning.palms-mismatch"
    assert m.params["report"] == "Huasaí: 41, Ungurahui: 38, Aguaje: 11"
    assert m.params["layer"] == "Huasaí: 40, Ungurahui: 0, Aguaje: 11"


# --- what the chat finds ---------------------------------------------------------------------
def test_the_inventory_is_one_fragment(fragments):
    inventory = next(f for f in fragments if f.title == "Inventario de palmeras por especie")
    assert "Huasaí (Euterpe precatoria): 41 palmeras; Ungurahui (Oenocarpus bataua): 38 palmeras; " \
           "Aguaje (Mauritia flexuosa): 11 palmeras. Total del vuelo: 90 palmeras" in inventory.text


def test_the_counts_per_photo_are_never_added_up(fragments, report):
    added = str(sum(p.palms for p in report.photos))
    assert int(added) > 90
    assert not any(added in f.text for f in fragments if f.kind != "IMAGE")


def test_one_fragment_per_photo_with_its_point(fragments, report):
    photos = [f for f in fragments if f.kind == "IMAGE"]
    first = report.photos[0]
    assert [f.image_index for f in photos] == [p.index for p in report.photos]
    assert photos[0].metadata == {"lat": first.lat, "lon": first.lon, "file": first.filename.lower()}


def test_the_fragments_follow_the_blocks_of_the_json(fragments):
    kinds = {f.title: f.kind for f in fragments}
    assert {"Datos del vuelo": "FLIGHT", "Fecha de las fotos": "FLIGHT", "Dron": "FLIGHT",
            "Fotos procesadas": "PHOTOS", "Fotos con más palmeras": "PHOTOS",
            "Cifras del inventario": "INVENTORY", "Total de palmeras": "INVENTORY",
            "Método de detección": "METHOD", "Confianza mínima": "METHOD"}.items() <= kinds.items()
    assert "11/12/2025" in next(f.text for f in fragments if f.title == "Fecha de las fotos")
    assert [f.position for f in fragments] == list(range(len(fragments)))
    assert all(f.text.strip() for f in fragments)


def test_every_figure_has_its_label_in_both_languages():
    for language in ("en", "es"):
        catalog = _catalog(language)
        assert all(f"fact.{f.key}" in catalog and f"report-section.{f.section}" in catalog for f in FIELDS)
        assert all(f"species.{key}" in catalog for key in PALM_SPECIES)
