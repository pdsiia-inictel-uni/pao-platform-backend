"""GeoTIFF (lectura del encabezado) y KMZ (defensas y mosaico) con archivos fabricados aquí."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from PIL.TiffImagePlugin import ImageFileDirectory_v2

from geoportal.compartido.domain.vo import SlugCapa
from geoportal.contextos.cargas.domain.vo import CargaRechazada, EstadoSrc, TipoDato
from geoportal.contextos.cargas.infrastructure.almacen import AlmacenTemporalDeCargas
from geoportal.contextos.cargas.infrastructure.geotiff import InspectorGeoTiffEncabezado
from geoportal.contextos.cargas.infrastructure.kmz import (
    CompositorDeMosaico,
    ConversorKmzAWorldImage,
    LectorKmz,
)

UTM_18S = (1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 32718)


def _geotiff(ruta: Path, *, modo="RGBA", tamano=(200, 100), claves=UTM_18S, georref=True,
             x0=556_000.0, y0=9_490_500.0, gsd=0.5, **guardar) -> Path:
    img = Image.new(modo, tamano)
    ifd = ImageFileDirectory_v2()
    if georref:
        ifd[33550] = (gsd, gsd, 0.0)
        ifd.tagtype[33550] = 12
        ifd[33922] = (0.0, 0.0, 0.0, x0, y0, 0.0)
        ifd.tagtype[33922] = 12
        if claves:
            ifd[34735] = claves
            ifd.tagtype[34735] = 3
    img.save(ruta, format="TIFF", tiffinfo=ifd, **guardar)
    return ruta


class TestInspectorGeoTiff:
    def test_utm_rgba(self, tmp_path):
        m = InspectorGeoTiffEncabezado().inspeccionar(_geotiff(tmp_path / "a.tif"))
        assert m.estado_src is EstadoSrc.DECLARADO and m.codigo_epsg == 32718
        assert m.nombres_bandas == ("RED_BAND", "GREEN_BAND", "BLUE_BAND", "ALPHA_BAND")
        assert m.tipo_dato is TipoDato.BYTE
        e = m.extension_wgs84
        assert -74.50 < e.min_x < e.max_x < -74.48 and -4.62 < e.min_y < e.max_y < -4.60
        assert m.gsd_cm == pytest.approx(50, abs=1)

    def test_tiff_sin_georreferencia(self, tmp_path):
        m = InspectorGeoTiffEncabezado().inspeccionar(
            _geotiff(tmp_path / "b.tif", modo="RGB", georref=False))
        assert m.estado_src is EstadoSrc.AUSENTE

    def test_indice_float32_una_banda(self, tmp_path):
        m = InspectorGeoTiffEncabezado().inspeccionar(_geotiff(tmp_path / "c.tif", modo="F"))
        assert m.nombres_bandas == ("GRAY_INDEX",) and m.tipo_dato is TipoDato.FLOAT32

    def test_utm_definido_por_usuario_se_reconoce(self, tmp_path):
        # ProjectedCSType = 32767 con los parámetros de UTM 18S sueltos.
        claves = (1, 1, 0, 8, 1024, 0, 1, 1, 2048, 0, 1, 4326, 3072, 0, 1, 32767,
                  3075, 0, 1, 1, 3080, 34736, 1, 0, 3082, 34736, 1, 1, 3083, 34736, 1, 2,
                  3092, 34736, 1, 3)
        ruta = tmp_path / "d.tif"
        img = Image.new("RGB", (10, 10))
        ifd = ImageFileDirectory_v2()
        ifd[33550] = (1.0, 1.0, 0.0)
        ifd.tagtype[33550] = 12
        ifd[33922] = (0.0, 0.0, 0.0, 556_000.0, 9_490_500.0, 0.0)
        ifd.tagtype[33922] = 12
        ifd[34735] = claves
        ifd.tagtype[34735] = 3
        ifd[34736] = (-75.0, 500_000.0, 10_000_000.0, 0.9996)
        ifd.tagtype[34736] = 12
        img.save(ruta, format="TIFF", tiffinfo=ifd)
        assert InspectorGeoTiffEncabezado().inspeccionar(ruta).codigo_epsg == 32718

    def test_crs_no_resoluble(self, tmp_path):
        claves = (1, 1, 0, 2, 1024, 0, 1, 1, 3072, 0, 1, 32767)
        m = InspectorGeoTiffEncabezado().inspeccionar(_geotiff(tmp_path / "e.tif", claves=claves))
        assert m.estado_src is EstadoSrc.NO_RESOLUBLE

    def test_bomba_declarada_no_se_descomprime(self, tmp_path):
        # Un encabezado escrito a mano que DECLARA 60 000 × 60 000 píxeles (3600 MP)
        # en menos de 200 bytes: se lee la declaración, nunca los píxeles.
        import struct
        entradas = [(256, 4, 1, 60_000), (257, 4, 1, 60_000), (258, 3, 1, 8), (277, 3, 1, 3)]
        ifd = struct.pack("<H", len(entradas)) + b"".join(
            struct.pack("<HHII", etiqueta, tipo, cuenta, valor)
            for etiqueta, tipo, cuenta, valor in entradas) + struct.pack("<I", 0)
        ruta = tmp_path / "f.tif"
        ruta.write_bytes(b"II*\x00" + struct.pack("<I", 8) + ifd)
        m = InspectorGeoTiffEncabezado().inspeccionar(ruta)
        assert ruta.stat().st_size < 200 and m.pixeles_totales == 3_600_000_000

    def test_archivo_ilegible(self, tmp_path):
        ruta = tmp_path / "g.tif"
        ruta.write_bytes(b"II*\x00" + b"\xff" * 4)
        with pytest.raises(CargaRechazada):
            InspectorGeoTiffEncabezado().inspeccionar(ruta)


def _png(color=(200, 50, 50, 255), tamano=(40, 30)) -> bytes:
    b = io.BytesIO()
    Image.new("RGBA", tamano, color).save(b, format="PNG")
    return b.getvalue()


def _kml(*superposiciones: tuple[str, float, float, float, float]) -> str:
    cuerpo = "".join(
        f"<GroundOverlay><Icon><href>{href}</href></Icon><LatLonBox><north>{n}</north>"
        f"<south>{s}</south><east>{e}</east><west>{w}</west></LatLonBox></GroundOverlay>"
        for href, n, s, e, w in superposiciones)
    return f'<kml xmlns="http://www.opengis.net/kml/2.2"><Document>{cuerpo}</Document></kml>'


def _kmz(ruta: Path, entradas: dict[str, bytes | str]) -> Path:
    with zipfile.ZipFile(ruta, "w") as z:
        for nombre, contenido in entradas.items():
            z.writestr(nombre, contenido)
    return ruta


@pytest.fixture
def conversor():
    return ConversorKmzAWorldImage(LectorKmz(50, 5 * 1024 * 1024), CompositorDeMosaico(64))


SLUG = SlugCapa("carga-prueba")


class TestKmz:
    def test_superposicion_simple(self, tmp_path, conversor):
        kmz = _kmz(tmp_path / "a.kmz", {"doc.kml": _kml(("files/o.png", -4.61, -4.62, -74.49, -74.50)),
                                        "files/o.png": _png()})
        r = conversor.convertir(kmz, SLUG)
        temporal = r.archivo.parent
        try:
            assert r.metadatos.codigo_epsg == 4326 and r.metadatos.numero_de_bandas == 4
            with zipfile.ZipFile(r.archivo) as z:
                assert sorted(z.namelist()) == ["carga-prueba.pgw", "carga-prueba.png", "carga-prueba.prj"]
        finally:
            r.cerrar()
        # La conversión trabaja en la carpeta temporal del sistema y no deja nada.
        assert not temporal.exists()

    def test_mosaico_descarta_la_vista_previa(self, tmp_path, conversor):
        kml = _kml(("a.png", -4.61, -4.62, -74.50, -74.51), ("b.png", -4.61, -4.62, -74.49, -74.50),
                   ("previa.png", -4.61, -4.62, -74.49, -74.51))
        kmz = _kmz(tmp_path / "m.kmz", {"doc.kml": kml, "a.png": _png(tamano=(100, 100)),
                                        "b.png": _png(tamano=(100, 100)),
                                        "previa.png": _png(tamano=(20, 10))})
        r = conversor.convertir(kmz, SLUG)
        try:
            assert r.metadatos.anchura_px == 200 and r.metadatos.altura_px == 100
            assert "2 teselas" in r.avisos[0] and "1 tesela de menor resolución" in r.avisos[0]
        finally:
            r.cerrar()

    @pytest.mark.parametrize("entradas,mensaje", [
        ({"doc.kml": _kml(("x.png", 1, 0, 1, 0)), "../../fuera.png": b"x"}, "escapa"),
        ({"doc.kml": '<?xml version="1.0"?><!DOCTYPE k [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
                     "<kml>&x;</kml>"}, "no es XML válido"),
        ({"doc.kml": _kml(("http://evil.example/a.png", 1, 0, 1, 0))}, "fuera del archivo"),
        ({"doc.kml": "<kml><Document><Placemark/></Document></kml>"}, "GroundOverlay"),
        ({"leeme.txt": "hola"}, "ningún .kml"),
        ({"doc.kml": _kml(("o.png", 1, 0, 1, 0)).replace("</LatLonBox>",
                                                          "<rotation>12</rotation></LatLonBox>"),
          "o.png": _png()}, "rotación"),
    ])
    def test_kmz_hostiles_o_invalidos(self, tmp_path, conversor, entradas, mensaje):
        with pytest.raises(CargaRechazada, match=mensaje):
            conversor.convertir(_kmz(tmp_path / "h.kmz", entradas), SLUG)

    def test_bomba_de_descompresion(self, tmp_path):
        lector = LectorKmz(50, 1024 * 1024)
        kmz = tmp_path / "bomba.kmz"
        with zipfile.ZipFile(kmz, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("doc.kml", "<kml/>")
            z.writestr("relleno.bin", b"\0" * (5 * 1024 * 1024))
        assert kmz.stat().st_size < 100_000
        with pytest.raises(CargaRechazada, match="descomprimido"):
            lector.leer(kmz, tmp_path / "x")

    def test_demasiadas_entradas(self, tmp_path):
        kmz = _kmz(tmp_path / "n.kmz", {f"{i}.txt": "x" for i in range(60)})
        with pytest.raises(CargaRechazada, match="más de 50"):
            LectorKmz(50, 1024 * 1024).leer(kmz, tmp_path / "y")


class TestAlmacenTemporal:
    def test_rechaza_por_firma_y_tamano_real(self):
        almacen = AlmacenTemporalDeCargas()
        with pytest.raises(CargaRechazada):
            almacen.guardar(SLUG, io.BytesIO(b"GIF89a" * 10), 1000)
        almacen.eliminar(SLUG)
        with pytest.raises(CargaRechazada, match="tamaño máximo"):
            almacen.guardar(SLUG, io.BytesIO(b"II*\x00" + b"\0" * 5000), 1000)
        almacen.eliminar(SLUG)

    def test_guarda_con_huella_y_se_borra(self):
        almacen = AlmacenTemporalDeCargas()
        r = almacen.guardar(SLUG, io.BytesIO(b"PKresto"), 1000)
        assert r.ruta.name == "carga-prueba.kmz" and len(r.sha256) == 64 and r.tamano_bytes == 9
        almacen.eliminar(SLUG)
        assert not r.ruta.parent.exists()


class TestSubidaNoDejaCopia:
    """La capa vive solo en GeoServer: tras la subida no queda nada en el backend."""

    def _caso(self, publicador, inspector):
        from datetime import datetime, timezone
        from geoportal.contextos.cargas.application.cargar_ortofoto import CargarOrtofoto
        from geoportal.contextos.cargas.domain.modelo import PoliticaDeCarga
        from geoportal.contextos.cargas.domain.vo import LimitesDeCarga

        class Repo:
            def contar_de_origen(self, ip):
                return 0

            def guardar(self, carga):
                return carga

        almacen = AlmacenTemporalDeCargas()
        rutas = []
        guardar = almacen.guardar

        def espiar(slug, contenido, limite):
            r = guardar(slug, contenido, limite)
            rutas.append(r.ruta)
            return r

        almacen.guardar = espiar
        caso = CargarOrtofoto(Repo(), almacen, inspector, None, publicador,
                              PoliticaDeCarga(LimitesDeCarga(10**8, 800, 3, 4, 50)), "cargas",
                              lambda: datetime.now(timezone.utc))
        return caso, rutas

    def _archivo(self, tmp_path):
        from geoportal.contextos.cargas.application.cargar_ortofoto import ArchivoSubido
        ruta = _geotiff(tmp_path / "orto.tif")
        return ArchivoSubido("orto.tif", ruta.stat().st_size, ruta.open("rb"), "127.0.0.1")

    def test_exito(self, tmp_path):
        publicadas = []

        class Publicador:
            def publicar(self, nombre, archivo, formato):
                assert archivo.exists()  # GeoServer recibe el archivo mientras existe
                publicadas.append(nombre)

            def despublicar(self, nombre):
                raise AssertionError("no debería retirarse")

        caso, rutas = self._caso(Publicador(), InspectorGeoTiffEncabezado())
        caso.ejecutar(self._archivo(tmp_path))
        assert publicadas and rutas and not rutas[0].parent.exists()

    def test_fallo_de_geoserver(self, tmp_path):
        from geoportal.compartido.application.excepciones import ServidorMapasNoDisponible

        class Publicador:
            def publicar(self, nombre, archivo, formato):
                raise ServidorMapasNoDisponible("caído")

            def despublicar(self, nombre):
                pass

        caso, rutas = self._caso(Publicador(), InspectorGeoTiffEncabezado())
        with pytest.raises(ServidorMapasNoDisponible):
            caso.ejecutar(self._archivo(tmp_path))
        assert rutas and not rutas[0].parent.exists()
