"""Pure domain: value objects, figures, policies and rules. No database or network."""

from __future__ import annotations

from decimal import Decimal

import pytest

from geoportal.analysis.domain.model.value_objects import BandValue, RgbaColor
from geoportal.analysis.domain.services import NoDataPixelPolicy, UtmConverter
from geoportal.projects.domain.model.aggregates import Project
from geoportal.projects.domain.services import slug_from
from geoportal.reports.domain.model.value_objects import PublishedRaster, Severity, is_pdf
from geoportal.reports.domain.services import (
    chat_unavailable_reason,
    compare_with_layers,
    sanitized_filename,
)
from geoportal.shared.domain.exceptions import InvalidCoordinate, InvalidDomainValue
from geoportal.shared.domain.figures import (
    ENGLISH,
    foreign_figures,
    format_number,
    numbers_in,
    vague_phrases,
)
from geoportal.shared.domain.value_objects import Coordinate, Extent, LayerName, LayerSlug
from geoportal.uploads.domain.exceptions import UploadRejected
from geoportal.uploads.domain.model.aggregates import new_upload_slug
from geoportal.uploads.domain.model.value_objects import (
    CrsStatus,
    DataType,
    GeographicBox,
    GeoTiffMetadata,
    ProductType,
    Representation,
    UploadLimits,
    WorldFile,
    band_names,
    recognize_format,
    title_from_filename,
)
from geoportal.uploads.domain.services import UploadPolicy


# --- shared ------------------------------------------------------------------------------
class TestValueObjects:
    def test_wgs84_coordinate_checks_ranges(self):
        assert Coordinate.wgs84(-74.49, -4.61).latitude == -4.61
        with pytest.raises(InvalidCoordinate):
            Coordinate.wgs84(181, 0)
        with pytest.raises(InvalidCoordinate):
            Coordinate.wgs84(0, -91)

    def test_degenerate_extent_is_rejected(self):
        with pytest.raises(InvalidDomainValue):
            Extent.in_wgs84(1, 1, 1, 2)

    @pytest.mark.parametrize("slug", ["ab", "-abc", "abc-", "ABC", "a_b", "a/b", "a" * 65, ""])
    def test_slug_rejects_what_could_alter_a_url(self, slug):
        with pytest.raises(InvalidDomainValue):
            LayerSlug(slug)

    def test_layer_name_rejects_ogc_injection(self):
        with pytest.raises(InvalidDomainValue):
            LayerName("uploads", "x&REQUEST=GetMap")
        assert LayerName.from_qualified("uploads:layer-1", "other").workspace == "uploads"

    def test_upload_slug_is_unpredictable(self):
        a, b = new_upload_slug(), new_upload_slug()
        assert a.value.startswith("upload-") and len(a.value) == 33 and a != b


class TestFigures:
    def test_spanish_and_english_format(self):
        assert format_number(Decimal("77288.57")) == "77 288,57"
        assert format_number(2576) == "2 576"
        assert format_number(Decimal("-4.611699")) == "-4,611699"
        assert format_number(Decimal("1.0100")) == "1,01"
        assert format_number(Decimal("77288.57"), ENGLISH) == "77,288.57"

    def test_numbers_in_both_conventions(self):
        assert numbers_in("77 288,57 m² y 1.355,86 y 46") == {
            Decimal("77288.57"), Decimal("1355.86"), Decimal(46)}
        assert numbers_in("77,288.57 m² and 46", ENGLISH) == {Decimal("77288.57"), Decimal(46)}

    def test_identifier_digits_are_not_counted(self):
        assert numbers_in("flight parinari-z1-v4, DJI_20251218_0164_V.JPG [F3]") == set()

    def test_foreign_figures_in_either_notation(self):
        allowed = {Decimal(2576), Decimal("63.63")}
        assert foreign_figures("son 2 576 árboles y 64 %", allowed) == ["64"]
        assert foreign_figures("there are 2,576 trees and 63.63 %", allowed) == []
        assert foreign_figures("hay 2 576 árboles y 63,63 %", allowed) == []

    def test_vagueness_in_both_languages(self):
        assert vague_phrases("hay aproximadamente 46 imágenes")
        assert vague_phrases("there are about 46 images")
        assert not vague_phrases("there are 46 images")


# --- projects ----------------------------------------------------------------------------
class TestProject:
    def test_slug_derived_from_the_name(self):
        assert slug_from("Aguajales de Parinari 2025") == "aguajales-de-parinari-2025"
        assert slug_from("Ñandú ¡Árbol!") == "nandu-arbol"
        assert slug_from("¿?") == "project"
        assert len(slug_from("x" * 300)) <= 60

    def test_name_and_description(self):
        with pytest.raises(InvalidDomainValue) as error:
            Project.new("   ", None)
        assert error.value.code == "project.name-required"
        with pytest.raises(InvalidDomainValue) as error:
            Project.new("x" * 121, None)
        assert error.value.params == {"maximum": 120}
        assert Project.new("  P  ", "   ").description is None


# --- uploads -----------------------------------------------------------------------------
def _metadata(**changes) -> GeoTiffMetadata:
    base = dict(crs_status=CrsStatus.DECLARED, epsg_code=32718,
                wgs84_extent=Extent.in_wgs84(-74.5, -4.62, -74.49, -4.61),
                width_px=1000, height_px=1000, band_names=band_names(4, False),
                gsd_cm=Decimal("5.00"), data_type=DataType.BYTE, with_palette=False)
    base.update(changes)
    return GeoTiffMetadata(**base)


@pytest.fixture
def policy() -> UploadPolicy:
    return UploadPolicy(UploadLimits(200 * 1024 * 1024, 800, 3, 4, 50))


def _code(callable_, *args) -> str:
    with pytest.raises(UploadRejected) as error:
        callable_(*args)
    return error.value.code


class TestUploadPolicy:
    def test_valid_rgba_without_warnings(self, policy):
        assert policy.validate(_metadata()) == []

    def test_without_crs_is_rejected(self, policy):
        assert _code(policy.validate, _metadata(crs_status=CrsStatus.MISSING,
                                                epsg_code=None)) == "upload.no-crs"

    def test_megapixel_bomb(self, policy):
        assert _code(policy.validate, _metadata(width_px=100_000, height_px=100_000)) \
            == "upload.too-many-megapixels"

    def test_single_band_only_as_index(self, policy):
        m = _metadata(band_names=band_names(1, False), data_type=DataType.FLOAT32)
        assert _code(policy.validate, m) == "upload.single-band-not-color"
        assert policy.validate(m, ProductType.VEGETATION_INDEX) == []

    def test_more_than_four_bands(self, policy):
        assert _code(policy.validate, _metadata(band_names=band_names(5, False))) \
            == "upload.too-many-bands"

    def test_warnings_without_alpha_16_bits_outside_peru_and_without_gsd(self, policy):
        warnings = policy.validate(_metadata(
            band_names=band_names(3, False), data_type=DataType.UINT16,
            wgs84_extent=Extent.in_wgs84(2, 40, 3, 41), gsd_cm=None))
        assert [w.code for w in warnings] == [
            "upload.warning.no-alpha", "upload.warning.more-than-8-bits",
            "upload.warning.outside-peru", "upload.warning.no-resolution"]

    def test_index_representation(self):
        assert ProductType.VEGETATION_INDEX.representation(1, DataType.FLOAT32) \
            is Representation.INDEX_RAMP
        assert ProductType.VEGETATION_INDEX.representation(1, DataType.BYTE) is Representation.COLOR

    def test_signed_and_unsigned_types_are_different(self):
        assert DataType.INT16 is not DataType.UINT16 and DataType.parse("INT16").name == "INT16"

    def test_unknown_type(self):
        assert _code(ProductType.parse, "LIDAR") == "upload.unknown-product-type"


class TestFormatsAndKmz:
    def test_signature_and_not_name(self):
        assert recognize_format(b"II*\x00").name == "GEOTIFF"
        assert recognize_format(b"II+\x00").name == "GEOTIFF"  # BigTIFF
        assert recognize_format(b"PK\x03\x04").name == "KMZ"
        assert _code(recognize_format, b"GIF8") == "upload.unknown-format"
        assert is_pdf(b"%PDF-1.7") and not is_pdf(b"PK\x03\x04")

    def test_invalid_lat_lon_box(self):
        assert _code(GeographicBox, 1, 0, -179, 179) == "kmz.east-not-greater"

    def test_world_file_uses_the_pixel_centre(self):
        wf = WorldFile.for_overlay(GeographicBox(-4.0, -5.0, -74.0, -75.0), 100, 100)
        lines = wf.content().splitlines()
        assert lines[0] == "0.01" and lines[3] == "-0.01"
        assert lines[4] == "-74.995" and lines[5] == "-4.005"

    def test_sanitized_title(self):
        assert title_from_filename("C:\\fake\\<script>orto.tif") == "script orto"
        assert title_from_filename(".bashrc") == "Uploaded orthophoto"
        assert title_from_filename(None) == "Uploaded orthophoto"


# --- analysis ----------------------------------------------------------------------------
class TestAnalysis:
    @pytest.mark.parametrize("lon,lat", [(-74.492009, -4.611699), (-77.03, -12.05),
                                         (-69.2, -12.6), (-80.6, -3.5)])
    def test_utm_matches_proj(self, lon, lat):
        from pyproj import Transformer
        utm = UtmConverter().convert(Coordinate.wgs84(lon, lat))
        easting, northing = Transformer.from_crs(4326, utm.crs.epsg_code,
                                                 always_xy=True).transform(lon, lat)
        assert utm.easting == pytest.approx(easting, abs=0.5)
        assert utm.northing == pytest.approx(northing, abs=0.5)

    def test_utm_zone_of_parinari(self):
        assert UtmConverter().convert(Coordinate.wgs84(-74.49, -4.61)).designation == "18S"

    def test_no_data_by_zero_alpha_and_sentinels(self):
        policy = NoDataPixelPolicy()
        assert policy.is_no_data([])
        assert policy.is_no_data([BandValue("RED_BAND", 0), BandValue("ALPHA_BAND", 0)])
        assert policy.is_no_data([BandValue("GRAY_INDEX", -3.4e38)])
        assert not policy.is_no_data([BandValue("RED_BAND", 0), BandValue("ALPHA_BAND", 255)])

    def test_colour_only_in_eight_bits(self):
        bands = [BandValue("RED_BAND", 30), BandValue("GREEN_BAND", 120), BandValue("BLUE_BAND", 40)]
        assert RgbaColor.from_bands(bands).hex == "#1E7828"
        assert RgbaColor.from_bands([BandValue("RED_BAND", 3000), *bands[1:]]) is None


# --- reports -----------------------------------------------------------------------------
class TestReports:
    REPORT = Extent.in_wgs84(-74.4935, -4.6160, -74.4910, -4.6110)

    def test_consistent(self):
        f = compare_with_layers(
            {"kmz": "heatmap.kmz"},
            [PublishedRaster("upload-x", "heatmap", Extent.in_wgs84(-74.5, -4.62, -74.49, -4.61))],
            self.REPORT)
        assert [x.code for x in f] == ["CONSISTENT"]

    def test_out_of_area_is_severe(self):
        f = compare_with_layers(
            {"kmz": "heatmap.kmz"},
            [PublishedRaster("upload-x", "heatmap", Extent.in_wgs84(-70, -10, -69, -9))],
            self.REPORT)
        assert f[0].severity is Severity.SEVERE

    def test_without_report_and_without_layer(self):
        assert compare_with_layers({}, [], None)[0].code == "NO_REPORT"
        assert compare_with_layers({"kmz": "a.kmz"}, [], None)[0].code == "NO_LAYER"

    def test_chat_only_with_extracted_and_indexed_report(self):
        assert chat_unavailable_reason(None, None)
        assert chat_unavailable_reason("READY", "INDEXING")
        assert chat_unavailable_reason("READY", "FAILED").code == "chat.unavailable.index-failed"
        assert chat_unavailable_reason("FAILED", None)
        assert chat_unavailable_reason("READY", "READY") is None

    def test_file_name(self):
        assert sanitized_filename('a<b>"c\\d/e.pdf') == "abcde.pdf"
        assert sanitized_filename("  ") == "report.pdf"


# --- territory ---------------------------------------------------------------------------
def test_real_political_division_locates_parinari():
    from geoportal.territory.infrastructure.geojson.political_division import (
        GeoJsonPoliticalDivision,
    )
    found = GeoJsonPoliticalDivision().locate(Extent.in_wgs84(-74.494, -4.616, -74.491, -4.611))
    assert found.departments == ["Loreto"] and found.provinces == ["Loreto"]


class TestNewPassword:
    """The minimum is 6 characters; the most used short passwords are refused."""

    def test_six_characters_are_enough(self):
        from geoportal.identity.domain.model.user import check_new_password
        assert check_new_password("palmar", "ana@inictel.edu.pe") == "palmar"

    @pytest.mark.parametrize("password", ["", "abc", "palma"])
    def test_shorter_is_refused(self, password):
        from geoportal.identity.domain.model.user import check_new_password
        with pytest.raises(InvalidDomainValue) as e:
            check_new_password(password, "ana@inictel.edu.pe")
        assert e.value.code == "user.password-too-short"

    @pytest.mark.parametrize("password", ["123456", "Qwerty", "aaaaaa", "anaana"])
    def test_obvious_is_refused(self, password):
        from geoportal.identity.domain.model.user import check_new_password
        with pytest.raises(InvalidDomainValue):
            check_new_password(password, "ana@inictel.edu.pe")


class TestTemporaryPassword:
    """Short and easy to type: 8 lower-case letters and digits, no look-alikes."""

    def test_eight_readable_characters_with_letters_and_digits(self):
        from geoportal.identity.infrastructure.security.passwords import TokenSecrets

        secrets_ = TokenSecrets()
        for _ in range(200):
            p = secrets_.temporary_password()
            assert len(p) == 8
            assert p == p.lower() and "-" not in p
            assert not set(p) & set("0o1li")
            assert any(c.isdigit() for c in p) and any(c.isalpha() for c in p)
