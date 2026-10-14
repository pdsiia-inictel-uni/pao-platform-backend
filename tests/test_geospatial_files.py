"""GeoTIFF (header reading) and KMZ (defenses and mosaic) with files built here."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from PIL.TiffImagePlugin import ImageFileDirectory_v2

from geoportal.shared.domain.value_objects import LayerSlug
from geoportal.uploads.domain.exceptions import UploadRejected
from geoportal.uploads.domain.model.value_objects import CrsStatus, DataType
from geoportal.uploads.infrastructure.geotiff.header_inspector import GeoTiffHeaderInspector
from geoportal.uploads.infrastructure.kmz.conversion import (
    KmzReader,
    KmzToWorldImageConverter,
    MosaicComposer,
)
from geoportal.uploads.infrastructure.storage.temporary_storage import TemporaryUploadStorage

UTM_18S = (1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 32718)


def _geotiff(path: Path, *, mode="RGBA", size=(200, 100), keys=UTM_18S, georeferenced=True,
             x0=556_000.0, y0=9_490_500.0, gsd=0.5, **save) -> Path:
    img = Image.new(mode, size)
    ifd = ImageFileDirectory_v2()
    if georeferenced:
        ifd[33550] = (gsd, gsd, 0.0)
        ifd.tagtype[33550] = 12
        ifd[33922] = (0.0, 0.0, 0.0, x0, y0, 0.0)
        ifd.tagtype[33922] = 12
        if keys:
            ifd[34735] = keys
            ifd.tagtype[34735] = 3
    img.save(path, format="TIFF", tiffinfo=ifd, **save)
    return path


class TestGeoTiffInspector:
    def test_utm_rgba(self, tmp_path):
        m = GeoTiffHeaderInspector().inspect(_geotiff(tmp_path / "a.tif"))
        assert m.crs_status is CrsStatus.DECLARED and m.epsg_code == 32718
        assert m.band_names == ("RED_BAND", "GREEN_BAND", "BLUE_BAND", "ALPHA_BAND")
        assert m.data_type is DataType.BYTE
        e = m.wgs84_extent
        assert -74.50 < e.min_x < e.max_x < -74.48 and -4.62 < e.min_y < e.max_y < -4.60
        assert m.gsd_cm == pytest.approx(50, abs=1)

    def test_tiff_without_georeference(self, tmp_path):
        m = GeoTiffHeaderInspector().inspect(
            _geotiff(tmp_path / "b.tif", mode="RGB", georeferenced=False))
        assert m.crs_status is CrsStatus.MISSING

    def test_single_band_float32_index(self, tmp_path):
        m = GeoTiffHeaderInspector().inspect(_geotiff(tmp_path / "c.tif", mode="F"))
        assert m.band_names == ("GRAY_INDEX",) and m.data_type is DataType.FLOAT32

    def test_user_defined_utm_is_recognized(self, tmp_path):
        # ProjectedCSType = 32767 with the loose parameters of UTM 18S.
        keys = (1, 1, 0, 8, 1024, 0, 1, 1, 2048, 0, 1, 4326, 3072, 0, 1, 32767,
                3075, 0, 1, 1, 3080, 34736, 1, 0, 3082, 34736, 1, 1, 3083, 34736, 1, 2,
                3092, 34736, 1, 3)
        path = tmp_path / "d.tif"
        img = Image.new("RGB", (10, 10))
        ifd = ImageFileDirectory_v2()
        ifd[33550] = (1.0, 1.0, 0.0)
        ifd.tagtype[33550] = 12
        ifd[33922] = (0.0, 0.0, 0.0, 556_000.0, 9_490_500.0, 0.0)
        ifd.tagtype[33922] = 12
        ifd[34735] = keys
        ifd.tagtype[34735] = 3
        ifd[34736] = (-75.0, 500_000.0, 10_000_000.0, 0.9996)
        ifd.tagtype[34736] = 12
        img.save(path, format="TIFF", tiffinfo=ifd)
        assert GeoTiffHeaderInspector().inspect(path).epsg_code == 32718

    def test_crs_not_resolvable(self, tmp_path):
        keys = (1, 1, 0, 2, 1024, 0, 1, 1, 3072, 0, 1, 32767)
        m = GeoTiffHeaderInspector().inspect(_geotiff(tmp_path / "e.tif", keys=keys))
        assert m.crs_status is CrsStatus.NOT_RESOLVABLE

    def test_declared_bomb_is_not_decompressed(self, tmp_path):
        # A hand written header that DECLARES 60,000 × 60,000 pixels (3600 MP) in
        # less than 200 bytes: the declaration is read, never the pixels.
        import struct
        entries = [(256, 4, 1, 60_000), (257, 4, 1, 60_000), (258, 3, 1, 8), (277, 3, 1, 3)]
        ifd = struct.pack("<H", len(entries)) + b"".join(
            struct.pack("<HHII", tag, kind, count, value)
            for tag, kind, count, value in entries) + struct.pack("<I", 0)
        path = tmp_path / "f.tif"
        path.write_bytes(b"II*\x00" + struct.pack("<I", 8) + ifd)
        m = GeoTiffHeaderInspector().inspect(path)
        assert path.stat().st_size < 200 and m.total_pixels == 3_600_000_000

    def test_unreadable_file(self, tmp_path):
        path = tmp_path / "g.tif"
        path.write_bytes(b"II*\x00" + b"\xff" * 4)
        with pytest.raises(UploadRejected):
            GeoTiffHeaderInspector().inspect(path)


def _png(color=(200, 50, 50, 255), size=(40, 30)) -> bytes:
    b = io.BytesIO()
    Image.new("RGBA", size, color).save(b, format="PNG")
    return b.getvalue()


def _kml(*overlays: tuple[str, float, float, float, float]) -> str:
    body = "".join(
        f"<GroundOverlay><Icon><href>{href}</href></Icon><LatLonBox><north>{n}</north>"
        f"<south>{s}</south><east>{e}</east><west>{w}</west></LatLonBox></GroundOverlay>"
        for href, n, s, e, w in overlays)
    return f'<kml xmlns="http://www.opengis.net/kml/2.2"><Document>{body}</Document></kml>'


def _kmz(path: Path, entries: dict[str, bytes | str]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, content in entries.items():
            z.writestr(name, content)
    return path


@pytest.fixture
def converter():
    return KmzToWorldImageConverter(KmzReader(50, 5 * 1024 * 1024), MosaicComposer(64))


SLUG = LayerSlug("upload-test")


class TestKmz:
    def test_simple_overlay(self, tmp_path, converter):
        kmz = _kmz(tmp_path / "a.kmz", {"doc.kml": _kml(("files/o.png", -4.61, -4.62, -74.49, -74.50)),
                                        "files/o.png": _png()})
        r = converter.convert(kmz, SLUG)
        temporary = r.file.parent
        try:
            assert r.metadata.epsg_code == 4326 and r.metadata.band_count == 4
            with zipfile.ZipFile(r.file) as z:
                assert sorted(z.namelist()) == ["upload-test.pgw", "upload-test.png", "upload-test.prj"]
        finally:
            r.close()
        # The conversion works in the temporary system folder and leaves nothing.
        assert not temporary.exists()

    def test_mosaic_discards_the_preview(self, tmp_path, converter):
        kml = _kml(("a.png", -4.61, -4.62, -74.50, -74.51), ("b.png", -4.61, -4.62, -74.49, -74.50),
                   ("preview.png", -4.61, -4.62, -74.49, -74.51))
        kmz = _kmz(tmp_path / "m.kmz", {"doc.kml": kml, "a.png": _png(size=(100, 100)),
                                        "b.png": _png(size=(100, 100)),
                                        "preview.png": _png(size=(20, 10))})
        r = converter.convert(kmz, SLUG)
        try:
            assert r.metadata.width_px == 200 and r.metadata.height_px == 100
            assert [w.code for w in r.warnings] == ["kmz.warning.mosaic",
                                                    "kmz.warning.mosaic-discarded-one"]
            assert r.warnings[0].params["tiles"] == 2
        finally:
            r.close()

    @pytest.mark.parametrize("entries,code", [
        ({"doc.kml": _kml(("x.png", 1, 0, 1, 0)), "../../outside.png": b"x"}, "kmz.zip-slip"),
        ({"doc.kml": '<?xml version="1.0"?><!DOCTYPE k [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
                     "<kml>&x;</kml>"}, "kmz.invalid-xml"),
        ({"doc.kml": _kml(("http://evil.example/a.png", 1, 0, 1, 0))}, "kmz.remote-image"),
        ({"doc.kml": "<kml><Document><Placemark/></Document></kml>"}, "kmz.no-ground-overlay"),
        ({"readme.txt": "hello"}, "kmz.no-kml"),
        ({"doc.kml": _kml(("o.png", 1, 0, 1, 0)).replace("</LatLonBox>",
                                                          "<rotation>12</rotation></LatLonBox>"),
          "o.png": _png()}, "kmz.rotated"),
    ])
    def test_hostile_or_invalid_kmz(self, tmp_path, converter, entries, code):
        with pytest.raises(UploadRejected) as error:
            converter.convert(_kmz(tmp_path / "h.kmz", entries), SLUG)
        assert error.value.code == code

    def test_decompression_bomb(self, tmp_path):
        reader = KmzReader(50, 1024 * 1024)
        kmz = tmp_path / "bomb.kmz"
        with zipfile.ZipFile(kmz, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("doc.kml", "<kml/>")
            z.writestr("filler.bin", b"\0" * (5 * 1024 * 1024))
        assert kmz.stat().st_size < 100_000
        with pytest.raises(UploadRejected) as error:
            reader.read(kmz, tmp_path / "x")
        assert error.value.code == "kmz.too-large-uncompressed"

    def test_too_many_entries(self, tmp_path):
        kmz = _kmz(tmp_path / "n.kmz", {f"{i}.txt": "x" for i in range(60)})
        with pytest.raises(UploadRejected) as error:
            KmzReader(50, 1024 * 1024).read(kmz, tmp_path / "y")
        assert error.value.params == {"maximum": 50}


class TestTemporaryStorage:
    def test_rejects_by_signature_and_real_size(self):
        storage = TemporaryUploadStorage()
        with pytest.raises(UploadRejected):
            storage.save(SLUG, io.BytesIO(b"GIF89a" * 10), 1000)
        storage.delete(SLUG)
        with pytest.raises(UploadRejected) as error:
            storage.save(SLUG, io.BytesIO(b"II*\x00" + b"\0" * 5000), 1000)
        assert error.value.code == "upload.too-large"
        storage.delete(SLUG)

    def test_saves_with_digest_and_is_deleted(self):
        storage = TemporaryUploadStorage()
        r = storage.save(SLUG, io.BytesIO(b"PK\x03\x04rest"), 1000)
        assert r.path.name == "upload-test.kmz" and len(r.sha256) == 64 and r.size_bytes == 8
        storage.delete(SLUG)
        assert not r.path.parent.exists()


class TestUploadLeavesNoCopy:
    """The layer lives only in GeoServer: after the upload nothing is left in the backend."""

    def _service(self, publisher, inspector):
        from datetime import datetime, timezone

        from geoportal.uploads.application.command_services import UploadLayerCommandService
        from geoportal.uploads.domain.model.value_objects import UploadLimits
        from geoportal.uploads.domain.services import UploadPolicy

        class Repository:
            def count_by_source(self, ip):
                return 0

            def save(self, upload):
                return upload

        storage = TemporaryUploadStorage()
        paths = []
        save = storage.save

        def spy(slug, content, limit):
            r = save(slug, content, limit)
            paths.append(r.path)
            return r

        storage.save = spy
        service = UploadLayerCommandService(Repository(), storage, inspector, None, publisher,
                                            UploadPolicy(UploadLimits(10**8, 800, 3, 4, 50)),
                                            "uploads", lambda: datetime.now(timezone.utc))
        return service, paths

    def _file(self, tmp_path):
        from geoportal.uploads.application.command_services import UploadedFile
        path = _geotiff(tmp_path / "orto.tif")
        return UploadedFile("orto.tif", path.stat().st_size, path.open("rb"), "127.0.0.1")

    def test_success(self, tmp_path):
        published = []

        class Publisher:
            def publish(self, name, file, format):
                assert file.exists()  # GeoServer receives the file while it exists
                published.append(name)

            def unpublish(self, name):
                raise AssertionError("it should not be withdrawn")

        service, paths = self._service(Publisher(), GeoTiffHeaderInspector())
        service.handle(self._file(tmp_path))
        assert published and paths and not paths[0].parent.exists()

    def test_geoserver_failure(self, tmp_path):
        from geoportal.shared.application.exceptions import MapServerUnavailable

        class Publisher:
            def publish(self, name, file, format):
                raise MapServerUnavailable("down")

            def unpublish(self, name):
                pass

        service, paths = self._service(Publisher(), GeoTiffHeaderInspector())
        with pytest.raises(MapServerUnavailable):
            service.handle(self._file(tmp_path))
        assert paths and not paths[0].parent.exists()
