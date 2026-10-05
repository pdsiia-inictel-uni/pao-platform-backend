"""
Aserciones de CLAUDE.md §6 contra el PDF real.

Este archivo es el criterio de aceptación de la FASE 1: si algo de aquí falla,
el parser no está listo para conectarse a nada.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from geoportal.contextos.reportes.infrastructure.parser.modelos import CodigoAdvertencia


# --------------------------------------------------------------------------
#  Plantilla y estado general
# --------------------------------------------------------------------------
def test_la_plantilla_se_reconoce(reporte):
    assert reporte.status == "READY"
    assert reporte.error_code is None
    assert reporte.template_version is not None
    assert reporte.template_version.startswith("tpl-")
    assert reporte.page_count == 6


def test_conserva_el_texto_crudo_como_red_de_seguridad(reporte):
    assert "Reporte de resultados" in reporte.raw_text
    assert "pro2c3e,s5a5d" in reporte.raw_text


# --------------------------------------------------------------------------
#  Vuelo (§6)
# --------------------------------------------------------------------------
def test_vuelo(reporte):
    v = reporte.vuelo
    assert v.flight_code == "parinari-z1-v4"
    assert v.zone == "z1"
    assert v.version == "v4"
    assert v.capture_date == date(2025, 12, 18)
    assert v.source_folder == "DJI_202512180846_012_parinari-z1-v4"


def test_generated_at(reporte):
    assert reporte.generated_at == datetime(2026, 5, 5, 23, 32, 32)


# --------------------------------------------------------------------------
#  Resumen y resultados globales (§6)
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "clave, valor",
    [
        ("total_imagenes", 200),
        ("imagenes_seleccionadas", 200),
        ("imagenes_procesadas_ok", 154),
        ("imagenes_con_fallo", 46),
        ("imagenes_pendientes", 0),
        ("seleccionadas_y_procesadas", 154),
        ("arboles_aguaje_estimados", 2576),
        ("imagenes_usadas_heatmap", 154),
    ],
)
def test_hechos_enteros(reporte, clave, valor):
    h = reporte.hecho(clave)
    assert h is not None, f"falta el hecho {clave}"
    assert h.numeric_value == Decimal(valor)
    assert h.confidence == 1.0


@pytest.mark.parametrize(
    "clave, valor, unidad",
    [
        ("cobertura_global_heatmap_pct", "24.39", "%"),
        ("area_acumulada_aguajal_m2", "77288.57", "m²"),
        ("area_aguajal_heatmap_m2", "24651.57", "m²"),
        ("area_cubierta_heatmap_m2", "101055.29", "m²"),
        ("gsd_cm_px", "1.0100", "cm/px"),
        ("area_por_arbol_m2", "30.00", "m²"),
        ("altura_objeto_m", "30.00", "m"),
    ],
)
def test_hechos_decimales_con_unidad(reporte, clave, valor, unidad):
    h = reporte.hecho(clave)
    assert h is not None, f"falta el hecho {clave}"
    assert h.numeric_value == Decimal(valor)
    assert h.unit == unidad
    assert h.confidence == 1.0


@pytest.mark.parametrize(
    "clave, valor",
    [("dispositivo", "GPU NVIDIA / CUDA"), ("modo_procesamiento", "Ultrarrápido")],
)
def test_hechos_de_texto(reporte, clave, valor):
    h = reporte.hecho(clave)
    assert h.fact_value == valor
    assert h.numeric_value is None
    assert h.confidence == 1.0


def test_estan_las_18_claves_esperadas(reporte):
    from geoportal.contextos.reportes.infrastructure.parser import plantilla

    assert [h.fact_key for h in reporte.summary_facts] == [c.clave for c in plantilla.CAMPOS]
    assert len(reporte.summary_facts) == 18


# --------------------------------------------------------------------------
#  TRAMPA 3 — el campo corrupto
# --------------------------------------------------------------------------
def test_el_campo_corrupto_queda_nulo_con_confianza_cero(reporte):
    h = reporte.hecho("cobertura_media_pct")
    assert h is not None
    assert h.numeric_value is None, "jamás se debe inventar un valor para este campo"
    assert h.fact_value is None
    assert h.confidence == 0.0
    # Se conserva el original para poder reprocesarlo cuando se corrija el parser.
    assert h.raw_source_text == "pro2c3e,s5a5d %as"
    # La unidad se sabe por la plantilla aunque el valor no se pueda leer.
    assert h.unit == "%"


def test_el_campo_corrupto_genera_advertencia(reporte):
    avisos = [
        w
        for w in reporte.warnings
        if w.codigo == CodigoAdvertencia.CAMPO_ILEGIBLE
        and w.detalle.get("fact_key") == "cobertura_media_pct"
    ]
    assert len(avisos) == 1


# --------------------------------------------------------------------------
#  Tabla de detalle (§6)
# --------------------------------------------------------------------------
def test_conteos_de_la_tabla(reporte):
    assert len(reporte.image_results) == 200
    assert sum(1 for i in reporte.image_results if i.estado == "OK") == 154
    assert sum(1 for i in reporte.image_results if i.estado == "FALLO") == 46


def test_max_arboles(reporte):
    mejor = max(
        (i for i in reporte.image_results if i.arboles_count is not None),
        key=lambda i: i.arboles_count,
    )
    assert mejor.arboles_count == 45
    assert mejor.image_index == 162


# --- TRAMPA 4: el ID no se deriva del nombre de archivo -------------------
def test_los_indices_son_los_de_la_columna_id(por_indice):
    assert sorted(por_indice) == list(range(200))
    assert por_indice[0].filename == "DJI_20251218091628_0001_V.JPG"
    # El 0002 no existe: el índice 1 es el archivo _0003_.
    assert por_indice[1].filename == "DJI_20251218091629_0003_V.JPG"
    assert por_indice[199].filename == "DJI_20251218092114_0201_V.JPG"


def test_fila_0(por_indice):
    f = por_indice[0]
    assert f.estado == "OK"
    assert f.usar is True
    assert f.cobertura_pct == Decimal("8.36")
    assert f.area_m2 == Decimal("178.04")
    assert f.arboles_count == 6
    assert (f.lat, f.lon) == (Decimal("-4.611699"), Decimal("-74.492009"))


def test_fila_1(por_indice):
    f = por_indice[1]
    assert f.estado == "OK"
    assert f.cobertura_pct == Decimal("7.48")
    assert f.area_m2 == Decimal("159.34")
    assert f.arboles_count == 5


def test_fila_162_el_maximo(por_indice):
    f = por_indice[162]
    assert f.filename == "DJI_20251218092017_0164_V.JPG"
    assert f.estado == "OK"
    assert f.cobertura_pct == Decimal("63.63")
    # TRAMPA 5: «1 355,86 m²» con espacio de millar.
    assert f.area_m2 == Decimal("1355.86")
    assert f.arboles_count == 45
    assert (f.lat, f.lon) == (Decimal("-4.614531"), Decimal("-74.493067"))


# --- TRAMPA 2: las filas FALLO van a NULL, jamás a 0 ----------------------
def test_fila_122_fallo(por_indice):
    f = por_indice[122]
    assert f.filename == "DJI_20251218091921_0124_V.JPG"
    assert f.estado == "FALLO"
    assert f.cobertura_pct is None
    assert f.area_m2 is None
    assert f.arboles_count is None
    # La coordenada SÍ viene, y es lo que permite ver en el mapa dónde falló.
    assert (f.lat, f.lon) == (Decimal("-4.615658"), Decimal("-74.492553"))


def test_fila_199_fallo(por_indice):
    f = por_indice[199]
    assert f.estado == "FALLO"
    assert f.cobertura_pct is None
    assert f.area_m2 is None
    assert f.arboles_count is None
    assert (f.lat, f.lon) == (Decimal("-4.612387"), Decimal("-74.493488"))


def test_ninguna_fila_fallida_trae_ceros(reporte):
    """El error que esta suite existe para impedir.

    Un 0 en lugar de NULL corrompe toda suma de área y todo conteo de árboles, y
    lo hace sin que ninguna consulta parezca fallar.
    """
    for f in (i for i in reporte.image_results if i.estado == "FALLO"):
        assert f.cobertura_pct is None, f"fila {f.image_index}"
        assert f.area_m2 is None, f"fila {f.image_index}"
        assert f.arboles_count is None, f"fila {f.image_index}"


def test_todas_las_filas_ok_traen_las_tres_medidas(reporte):
    for f in (i for i in reporte.image_results if i.estado == "OK"):
        assert f.cobertura_pct is not None, f"fila {f.image_index}"
        assert f.area_m2 is not None, f"fila {f.image_index}"
        assert f.arboles_count is not None, f"fila {f.image_index}"


def test_todas_las_filas_tienen_coordenada(reporte):
    """Incluidas las fallidas: son 200 puntos en el mapa, no 154."""
    sin_geo = [i.image_index for i in reporte.image_results if i.lat is None]
    assert sin_geo == []


def test_las_coordenadas_caen_en_loreto(reporte):
    """Cordura geográfica: Parinari, Loreto (Perú). Detecta lat/lon invertidas."""
    for f in reporte.image_results:
        assert -5.0 < float(f.lat) < -4.0, f"fila {f.image_index}"
        assert -75.0 < float(f.lon) < -74.0, f"fila {f.image_index}"


# --- TRAMPA 1: el encabezado repetido ------------------------------------
def test_el_encabezado_repetido_no_se_cuela_como_fila(reporte):
    """Aparece 6 veces (una por página). Si se colara, habría más de 200 filas."""
    assert len(reporte.image_results) == 200
    assert not any(
        i.filename.startswith("Archivo") or i.estado not in ("OK", "FALLO", "PENDIENTE")
        for i in reporte.image_results
    )


# --------------------------------------------------------------------------
#  Assets (§6)
# --------------------------------------------------------------------------
def test_assets(reporte):
    assert {a.asset_type: a.filename for a in reporte.assets} == {
        "heatmap_visual": "heatmap_cobertura_visual.png",
        "raster_cobertura": "heatmap_cobertura_pct.tif",
        "kml": "heatmap_cobertura.kml",
        "kmz": "heatmap_cobertura.kmz",
    }


# --------------------------------------------------------------------------
#  Consistencia cruzada (§6)
# --------------------------------------------------------------------------
def test_el_fixture_es_internamente_consistente(reporte):
    """El resumen y la tabla cuentan lo mismo, y las fechas concuerdan.

    Con este PDF la única advertencia legítima es la del campo corrupto.
    """
    inesperadas = [
        w for w in reporte.warnings if w.codigo != CodigoAdvertencia.CAMPO_ILEGIBLE
    ]
    assert inesperadas == [], f"advertencias no esperadas: {inesperadas}"
    assert len(reporte.warnings) == 1


# --------------------------------------------------------------------------
#  Serialización
# --------------------------------------------------------------------------
def test_el_json_no_pierde_precision(reporte):
    import json

    from geoportal.contextos.reportes.infrastructure.parser import a_json

    datos = json.loads(a_json(reporte))
    hecho = next(
        h for h in datos["summary_facts"] if h["fact_key"] == "area_acumulada_aguajal_m2"
    )
    # Cadena, no float: 77288.57 en coma flotante binaria no es 77288,57.
    assert hecho["numeric_value"] == "77288.57"
    assert isinstance(hecho["numeric_value"], str)
    assert datos["vuelo"]["capture_date"] == "2025-12-18"
    assert datos["generated_at"] == "2026-05-05 23:32:32"
    assert len(datos["image_results"]) == 200
