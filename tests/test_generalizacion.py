"""
¿Generaliza el parser, o está ajustado al único PDF que hemos visto?

CLAUDE.md §12 pide para la FASE 6 «un segundo PDF real de otro vuelo». **No lo
tenemos**: solo existe `reporte_resultados.pdf`. Esta suite es lo más cerca que
se puede llegar sin él, y conviene saber en qué se queda corta.

Lo que SÍ demuestra: que nada está fijado al fixture. Otro vuelo, otra zona,
otra fecha, otro número de filas (317 en vez de 200), otros valores, y campos
corruptos en sitios distintos. Si el parser hubiera memorizado algo del
documento original —un conteo, un orden, una posición— esto lo destapa.

Lo que NO puede demostrar: que el software emisor no varíe algo que no se nos ha
ocurrido imitar. Ese riesgo solo lo cierra un PDF real, y hasta entonces la
detección de plantilla es la red que lo contiene: ante cualquier desviación,
falla en vez de extraer a medias.
"""

from __future__ import annotations

import random
from decimal import Decimal

import pytest

from geoportal.contextos.reportes.infrastructure.parser import parsear, plantilla
from geoportal.contextos.reportes.infrastructure.parser.modelos import CodigoAdvertencia

from .test_consistencia import _pdf_de_una_pagina


def _reporte_sintetico(
    *,
    carpeta: str,
    filas: list[tuple[int, str, str, str]],
    totales: dict[str, int],
    globales: dict[str, str],
) -> list[str]:
    """Un reporte completo con la plantilla EXACTA y contenido distinto."""
    lineas = [
        "Reporte de resultados - Aguajales",
        "Generado: 2026-07-14 08:15:00",
        plantilla.TITULOS_SECCION[0],
        f"{plantilla.ETIQUETA_CARPETA_IMAGENES} D:/vuelos/{carpeta}",
        plantilla.TITULOS_SECCION[1],
    ]
    for c in plantilla.SECCION_2:
        lineas.append(f"{c.etiqueta} {totales.get(c.clave, 0)}")

    lineas.append(plantilla.TITULOS_SECCION[2])
    for c in plantilla.SECCION_3:
        valor = globales.get(c.clave, "1")
        lineas.append(f"{c.etiqueta} {valor}{(' ' + c.unidad) if c.unidad else ''}")

    lineas.append(plantilla.TITULOS_SECCION[3])
    for c in plantilla.SECCION_4:
        valor = globales.get(c.clave, "1")
        lineas.append(f"{c.etiqueta} {valor}{(' ' + c.unidad) if c.unidad else ''}")

    lineas.append(plantilla.TITULOS_SECCION[4])
    for i, (indice, archivo, estado, resto) in enumerate(filas):
        # El encabezado se repite cada 40 filas, imitando el salto de página del
        # documento real.
        if i % 40 == 0:
            lineas.append(plantilla.ENCABEZADO_TABLA)
        lineas.append(f"{indice} {archivo} S\u00ed {estado} {resto}")

    lineas += [
        plantilla.TITULOS_SECCION[5],
        "Heatmap visual otro_heatmap.png",
        "Raster de cobertura otro_raster.tif",
        "KML otro.kml",
        "KMZ otro.kmz",
    ]
    return lineas


@pytest.fixture(scope="module")
def otro_vuelo(tmp_path_factory):
    """317 imágenes, 249 OK y 68 fallidas, en otra zona y otra fecha."""
    aleatorio = random.Random(20260714)
    filas: list[tuple[int, str, str, str]] = []
    total_area = Decimal(0)
    max_arboles = (0, -1)

    # Los índices SALTAN respecto al número de archivo, igual que en el original
    # (allí el índice 1 era el archivo _0003_). Si el parser dedujera el índice
    # del nombre en vez de leer la columna, esto lo destaparía.
    numero_archivo = 7
    for indice in range(317):
        numero_archivo += aleatorio.choice([1, 1, 1, 2, 3])
        archivo = f"DJI_20260714{indice % 60:02d}{indice % 50:02d}{indice % 40:02d}_{numero_archivo:04d}_V.JPG"

        if indice % 7 == 3:  # 68 fallidas
            filas.append((indice, archivo, "Fallo", "- - - -3,912345, -73,101112"))
            continue

        cobertura = Decimal(aleatorio.randrange(50, 9500)) / 100
        area = (cobertura * Decimal("21.3")).quantize(Decimal("0.01"))
        arboles = int(area / 30)
        total_area += area
        if arboles > max_arboles[0]:
            max_arboles = (arboles, indice)

        # Con separador de millar cuando toca, como el documento real.
        area_txt = f"{area:,.2f}".replace(",", "\u0000").replace(".", ",").replace("\u0000", " ")
        filas.append((
            indice, archivo, "OK",
            f"{cobertura:.2f}".replace(".", ",") + f" % {area_txt} m\u00b2 {arboles} "
            f"-3,9{indice:05d}, -73,1{indice:05d}",
        ))

    ok = sum(1 for f in filas if f[2] == "OK")
    fallo = sum(1 for f in filas if f[2] == "Fallo")

    lineas = _reporte_sintetico(
        carpeta="DJI_202607140815_044_yanayacu-z3-v2",
        filas=filas,
        totales={
            "total_imagenes": 317,
            "imagenes_seleccionadas": 317,
            "imagenes_procesadas_ok": ok,
            "imagenes_con_fallo": fallo,
            "imagenes_pendientes": 0,
            "seleccionadas_y_procesadas": ok,
        },
        globales={
            # Campo corrupto en OTRO sitio: aquí es el GSD, no la cobertura media.
            "gsd_cm_px": "0x,y8z7w",
            "cobertura_media_pct": "31,08",
            "area_acumulada_aguajal_m2": f"{total_area:,.2f}".replace(",", "\u0000")
                                        .replace(".", ",").replace("\u0000", " "),
            "arboles_aguaje_estimados": "9 431",
            "dispositivo": "CPU Intel / OpenVINO",
            "modo_procesamiento": "Preciso",
        },
    )

    ruta = tmp_path_factory.mktemp("otro") / "yanayacu.pdf"
    ruta.write_bytes(_pdf_de_una_pagina(lineas))
    return {
        "reporte": parsear(ruta),
        "ok": ok, "fallo": fallo,
        "area": total_area,
        "max_arboles": max_arboles,
    }


# --------------------------------------------------------------------------
def test_la_plantilla_se_reconoce_y_su_huella_es_la_misma(otro_vuelo):
    """La huella es de la ESTRUCTURA, no de los valores: dos vuelos del mismo
    emisor deben compartir `template_version`. Si dependiera del contenido, cada
    vuelo parecería una plantilla nueva y la alarma de §7 se dispararía siempre."""
    r = otro_vuelo["reporte"]
    assert r.status == "READY", r.error_message
    assert r.template_version is not None

    from .conftest import PARINARI_V4
    assert r.template_version == parsear(PARINARI_V4).template_version


def test_el_vuelo_se_extrae_de_otra_carpeta(otro_vuelo):
    v = otro_vuelo["reporte"].vuelo
    assert v.flight_code == "yanayacu-z3-v2"
    assert v.zone == "z3"
    assert v.version == "v2"
    assert str(v.capture_date) == "2026-07-14"


def test_lee_317_filas_y_no_200(otro_vuelo):
    """El conteo del fixture no está incrustado en ninguna parte."""
    r = otro_vuelo["reporte"]
    assert len(r.image_results) == 317
    assert sum(1 for i in r.image_results if i.estado == "OK") == otro_vuelo["ok"]
    assert sum(1 for i in r.image_results if i.estado == "FALLO") == otro_vuelo["fallo"]


def test_descarta_los_ocho_encabezados_repetidos(otro_vuelo):
    """Este documento repite el encabezado cada 40 filas: ocho veces, no seis.
    Si el descarte dependiera del número de páginas del fixture, sobrarían filas."""
    indices = [i.image_index for i in otro_vuelo["reporte"].image_results]
    assert indices == list(range(317))


def test_los_indices_no_se_derivan_del_nombre_de_archivo(otro_vuelo):
    """Aquí los saltos son aleatorios y mayores que en el fixture."""
    filas = otro_vuelo["reporte"].image_results
    numeros = [int(f.filename.split("_")[2]) for f in filas]
    assert numeros != [f.image_index for f in filas]
    assert numeros[-1] > 317  # los archivos van muy por delante de los índices


def test_las_areas_suman_lo_que_declara_la_seccion_3(otro_vuelo):
    """La misma comprobación cruzada que cuadra al céntimo en el fixture real,
    sobre cifras completamente distintas."""
    r = otro_vuelo["reporte"]
    sumado = sum(i.area_m2 for i in r.image_results if i.area_m2 is not None)
    assert sumado == otro_vuelo["area"]
    assert r.hecho("area_acumulada_aguajal_m2").numeric_value == otro_vuelo["area"]


def test_el_maximo_de_arboles_es_el_de_este_vuelo(otro_vuelo):
    arboles, indice = otro_vuelo["max_arboles"]
    mejor = max(
        (i for i in otro_vuelo["reporte"].image_results if i.arboles_count is not None),
        key=lambda i: i.arboles_count,
    )
    assert (mejor.arboles_count, mejor.image_index) == (arboles, indice)


def test_un_campo_corrupto_EN_OTRO_SITIO_tambien_se_detecta(otro_vuelo):
    """En el fixture el campo roto es «cobertura media». Aquí es el GSD.

    Es la prueba de que el tratamiento del dato ilegible es general y no un
    parche para el caso concreto que apareció primero.
    """
    r = otro_vuelo["reporte"]

    gsd = r.hecho("gsd_cm_px")
    assert gsd.numeric_value is None
    assert gsd.confidence == 0.0
    assert gsd.raw_source_text.startswith("0x,y8z7w")
    assert gsd.unit == "cm/px"

    # Y la cobertura media, que aquí SÍ llega bien, se lee sin problema.
    assert r.hecho("cobertura_media_pct").numeric_value == Decimal("31.08")
    assert r.hecho("cobertura_media_pct").confidence == 1.0


def test_las_68_fallidas_siguen_yendo_a_null_con_su_coordenada(otro_vuelo):
    fallidas = [i for i in otro_vuelo["reporte"].image_results if i.estado == "FALLO"]
    assert len(fallidas) == otro_vuelo["fallo"]
    for f in fallidas:
        assert (f.cobertura_pct, f.area_m2, f.arboles_count) == (None, None, None)
        assert f.lat is not None and f.lon is not None


def test_los_assets_son_los_de_este_reporte(otro_vuelo):
    assert {a.asset_type: a.filename for a in otro_vuelo["reporte"].assets} == {
        "heatmap_visual": "otro_heatmap.png",
        "raster_cobertura": "otro_raster.tif",
        "kml": "otro.kml",
        "kmz": "otro.kmz",
    }


def test_la_unica_advertencia_es_la_del_campo_corrupto(otro_vuelo):
    """Los conteos declarados coinciden con los contados y las fechas concuerdan,
    así que no debe aparecer ninguna inconsistencia inventada."""
    codigos = [w.codigo for w in otro_vuelo["reporte"].warnings]
    assert codigos == [CodigoAdvertencia.CAMPO_ILEGIBLE]
