"""Dominio puro: value objects, cifras, políticas y reglas. Sin base de datos ni red."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from geoportal.compartido.domain.cifras import contiene_vaguedad, formato_es, intrusas, numeros_de
from geoportal.compartido.domain.excepciones import CoordenadaInvalida, DatoDeDominioInvalido
from geoportal.compartido.domain.vo import Coordenada, Extension, NombreCapa, SlugCapa
from geoportal.contextos.analisis.domain.modelo import (
    ColorRgba,
    ConversorUtm,
    PoliticaPixelSinDato,
    ValorBanda,
)
from geoportal.contextos.cargas.domain.modelo import PoliticaDeCarga, nuevo_slug_de_carga
from geoportal.contextos.cargas.domain.vo import (
    CargaRechazada,
    EstadoSrc,
    LimitesDeCarga,
    MetadatosGeoTiff,
    RecuadroGeografico,
    Representacion,
    TipoDato,
    TipoProducto,
    WorldFile,
    nombres_de_bandas,
    reconocer_formato,
    titulo_desde_nombre_de_archivo,
)
from geoportal.contextos.proyectos.domain.modelo import Proyecto, slug_de
from geoportal.contextos.reportes.domain.modelo import (
    Gravedad,
    RasterPublicado,
    cotejar,
    es_pdf,
    motivo_chat_no_disponible,
    nombre_de_archivo_saneado,
)
from geoportal.contextos.territorio.domain.ubicacion import UbicacionAdministrativa, enumerar


# --- compartido ------------------------------------------------------------------------
class TestValueObjects:
    def test_coordenada_wgs84_valida_rangos(self):
        assert Coordenada.wgs84(-74.49, -4.61).latitud == -4.61
        with pytest.raises(CoordenadaInvalida):
            Coordenada.wgs84(181, 0)
        with pytest.raises(CoordenadaInvalida):
            Coordenada.wgs84(0, -91)

    def test_extension_degenerada_se_rechaza(self):
        with pytest.raises(DatoDeDominioInvalido):
            Extension.en_wgs84(1, 1, 1, 2)

    @pytest.mark.parametrize("slug", ["ab", "-abc", "abc-", "ABC", "a_b", "a/b", "a" * 65, ""])
    def test_slug_rechaza_lo_que_podria_alterar_una_url(self, slug):
        with pytest.raises(DatoDeDominioInvalido):
            SlugCapa(slug)

    def test_nombre_de_capa_rechaza_inyeccion_ogc(self):
        with pytest.raises(DatoDeDominioInvalido):
            NombreCapa("cargas", "x&REQUEST=GetMap")
        assert NombreCapa.desde_cualificado("cargas:capa-1", "otro").workspace == "cargas"

    def test_slug_de_carga_es_imprevisible(self):
        a, b = nuevo_slug_de_carga(), nuevo_slug_de_carga()
        assert a.valor.startswith("carga-") and len(a.valor) == 32 and a != b


class TestCifras:
    def test_formato_espanol(self):
        assert formato_es(Decimal("77288.57")) == "77 288,57"
        assert formato_es(2576) == "2 576"
        assert formato_es(Decimal("-4.611699")) == "-4,611699"
        assert formato_es(Decimal("1.0100")) == "1,01"

    def test_numeros_en_las_dos_convenciones(self):
        assert numeros_de("77 288,57 m² y 1.355,86 y 46") == {
            Decimal("77288.57"), Decimal("1355.86"), Decimal(46)}

    def test_no_cuenta_digitos_de_identificadores(self):
        assert numeros_de("vuelo parinari-z1-v4, DJI_20251218_0164_V.JPG [F3]") == set()

    def test_intrusas_y_vaguedad(self):
        assert intrusas("son 2 576 árboles y 64 %", {Decimal(2576)}) == ["64"]
        assert contiene_vaguedad("hay aproximadamente 46 imágenes")


# --- proyectos --------------------------------------------------------------------------
class TestProyecto:
    def test_slug_derivado_del_nombre(self):
        assert slug_de("Aguajales de Parinari 2025") == "aguajales-de-parinari-2025"
        assert slug_de("Ñandú ¡Árbol!") == "nandu-arbol"
        assert slug_de("¿?") == "proyecto"
        assert len(slug_de("x" * 300)) <= 60

    def test_nombre_y_descripcion(self):
        with pytest.raises(DatoDeDominioInvalido, match="necesita un nombre"):
            Proyecto.nuevo("   ", None)
        with pytest.raises(DatoDeDominioInvalido, match="120"):
            Proyecto.nuevo("x" * 121, None)
        assert Proyecto.nuevo("  P  ", "   ").descripcion is None


# --- cargas -----------------------------------------------------------------------------
def _metadatos(**cambios) -> MetadatosGeoTiff:
    base = dict(estado_src=EstadoSrc.DECLARADO, codigo_epsg=32718,
                extension_wgs84=Extension.en_wgs84(-74.5, -4.62, -74.49, -4.61),
                anchura_px=1000, altura_px=1000, nombres_bandas=nombres_de_bandas(4, False),
                gsd_cm=Decimal("5.00"), tipo_dato=TipoDato.BYTE, con_paleta=False)
    base.update(cambios)
    return MetadatosGeoTiff(**base)


@pytest.fixture
def politica() -> PoliticaDeCarga:
    return PoliticaDeCarga(LimitesDeCarga(200 * 1024 * 1024, 800, 3, 4, 50))


class TestPoliticaDeCarga:
    def test_rgba_valido_sin_avisos(self, politica):
        assert politica.validar(_metadatos()) == []

    def test_sin_src_se_rechaza(self, politica):
        with pytest.raises(CargaRechazada, match="TIFF corriente"):
            politica.validar(_metadatos(estado_src=EstadoSrc.AUSENTE, codigo_epsg=None))

    def test_bomba_de_megapixeles(self, politica):
        with pytest.raises(CargaRechazada, match="megapíxeles"):
            politica.validar(_metadatos(anchura_px=100_000, altura_px=100_000))

    def test_monobanda_solo_como_indice(self, politica):
        m = _metadatos(nombres_bandas=nombres_de_bandas(1, False), tipo_dato=TipoDato.FLOAT32)
        with pytest.raises(CargaRechazada, match="Índice de vegetación"):
            politica.validar(m)
        assert politica.validar(m, TipoProducto.INDICE_VEGETACION) == []

    def test_mas_de_cuatro_bandas(self, politica):
        with pytest.raises(CargaRechazada, match="multiespectral"):
            politica.validar(_metadatos(nombres_bandas=nombres_de_bandas(5, False)))

    def test_avisos_sin_alfa_16_bits_fuera_del_peru_y_sin_gsd(self, politica):
        avisos = politica.validar(_metadatos(
            nombres_bandas=nombres_de_bandas(3, False), tipo_dato=TipoDato.UINT16,
            extension_wgs84=Extension.en_wgs84(2, 40, 3, 41), gsd_cm=None))
        assert len(avisos) == 4

    def test_representacion_del_indice(self):
        assert TipoProducto.INDICE_VEGETACION.representacion(1, TipoDato.FLOAT32) \
            is Representacion.RAMPA_INDICE
        assert TipoProducto.INDICE_VEGETACION.representacion(1, TipoDato.BYTE) is Representacion.COLOR

    def test_tipo_desconocido(self):
        with pytest.raises(CargaRechazada):
            TipoProducto.desde("LIDAR")


class TestFormatosYKmz:
    def test_firma_y_no_nombre(self):
        assert reconocer_formato(b"II*\x00").name == "GEOTIFF"
        assert reconocer_formato(b"II+\x00").name == "GEOTIFF"  # BigTIFF
        assert reconocer_formato(b"PK\x03\x04").name == "KMZ"
        with pytest.raises(CargaRechazada):
            reconocer_formato(b"GIF8")
        assert es_pdf(b"%PDF-1.7") and not es_pdf(b"PK\x03\x04")

    def test_lat_lon_box_invalido(self):
        with pytest.raises(CargaRechazada, match="antimeridiano"):
            RecuadroGeografico(1, 0, -179, 179)

    def test_world_file_usa_el_centro_del_pixel(self):
        wf = WorldFile.para_superposicion(RecuadroGeografico(-4.0, -5.0, -74.0, -75.0), 100, 100)
        lineas = wf.contenido().splitlines()
        assert lineas[0] == "0.01" and lineas[3] == "-0.01"
        assert lineas[4] == "-74.995" and lineas[5] == "-4.005"

    def test_titulo_saneado(self):
        assert titulo_desde_nombre_de_archivo("C:\\fake\\<script>orto.tif") == "script orto"
        assert titulo_desde_nombre_de_archivo(".bashrc") == "Ortofoto cargada"
        assert titulo_desde_nombre_de_archivo(None) == "Ortofoto cargada"


# --- análisis ---------------------------------------------------------------------------
class TestAnalisis:
    @pytest.mark.parametrize("lon,lat", [(-74.492009, -4.611699), (-77.03, -12.05),
                                         (-69.2, -12.6), (-80.6, -3.5)])
    def test_utm_coincide_con_proj(self, lon, lat):
        from pyproj import Transformer
        utm = ConversorUtm().convertir(Coordenada.wgs84(lon, lat))
        este, norte = Transformer.from_crs(4326, utm.src.codigo_epsg, always_xy=True).transform(lon, lat)
        assert utm.este == pytest.approx(este, abs=0.5)
        assert utm.norte == pytest.approx(norte, abs=0.5)

    def test_zona_utm_de_parinari(self):
        assert ConversorUtm().convertir(Coordenada.wgs84(-74.49, -4.61)).designacion == "18S"

    def test_sin_dato_por_alfa_cero_y_centinelas(self):
        politica = PoliticaPixelSinDato()
        assert politica.es_sin_dato([])
        assert politica.es_sin_dato([ValorBanda("RED_BAND", 0), ValorBanda("ALPHA_BAND", 0)])
        assert politica.es_sin_dato([ValorBanda("GRAY_INDEX", -3.4e38)])
        assert not politica.es_sin_dato([ValorBanda("RED_BAND", 0), ValorBanda("ALPHA_BAND", 255)])

    def test_color_solo_en_ocho_bits(self):
        bandas = [ValorBanda("RED_BAND", 30), ValorBanda("GREEN_BAND", 120), ValorBanda("BLUE_BAND", 40)]
        assert ColorRgba.desde_bandas(bandas).hex == "#1E7828"
        assert ColorRgba.desde_bandas([ValorBanda("RED_BAND", 3000), *bandas[1:]]) is None


# --- reportes ---------------------------------------------------------------------------
class TestReportes:
    REPORTE = Extension.en_wgs84(-74.4935, -4.6160, -74.4910, -4.6110)

    def test_coherente(self):
        h = cotejar({"kmz": "heatmap.kmz"},
                    [RasterPublicado("carga-x", "heatmap", Extension.en_wgs84(-74.5, -4.62, -74.49, -4.61))],
                    self.REPORTE)
        assert [x.codigo for x in h] == ["COHERENTE"]

    def test_fuera_de_zona_es_grave(self):
        h = cotejar({"kmz": "heatmap.kmz"},
                    [RasterPublicado("carga-x", "heatmap", Extension.en_wgs84(-70, -10, -69, -9))],
                    self.REPORTE)
        assert h[0].gravedad is Gravedad.GRAVE

    def test_sin_reporte_y_sin_ortofoto(self):
        assert cotejar({}, [], None)[0].codigo == "SIN_REPORTE"
        assert cotejar({"kmz": "a.kmz"}, [], None)[0].codigo == "SIN_ORTOFOTO"

    def test_chat_solo_con_reporte_extraido_e_indexado(self):
        assert motivo_chat_no_disponible(None, None)
        assert motivo_chat_no_disponible("READY", "INDEXING")
        assert "indexar" in motivo_chat_no_disponible("READY", "FAILED")
        assert motivo_chat_no_disponible("FAILED", None)
        assert motivo_chat_no_disponible("READY", "READY") is None

    def test_nombre_de_archivo(self):
        assert nombre_de_archivo_saneado('a<b>"c\\d/e.pdf') == "abcde.pdf"
        assert nombre_de_archivo_saneado("  ") == "reporte.pdf"


# --- territorio -------------------------------------------------------------------------
def test_enumeracion_con_e_ante_sonido_i():
    assert enumerar(["Loreto", "Ica"]) == "Loreto e Ica"
    assert enumerar(["Loreto", "Hierro"]) == "Loreto y Hierro"
    assert UbicacionAdministrativa(["Loreto"], ["Loreto", "Maynas"]).describir() == \
        "las provincias de Loreto y Maynas, departamento de Loreto"


def test_division_politica_real_ubica_parinari():
    from geoportal.contextos.territorio.infrastructure.geojson import DivisionPoliticaGeoJson
    u = DivisionPoliticaGeoJson().ubicar(Extension.en_wgs84(-74.494, -4.616, -74.491, -4.611))
    assert u.departamentos == ["Loreto"] and u.provincias == ["Loreto"]
