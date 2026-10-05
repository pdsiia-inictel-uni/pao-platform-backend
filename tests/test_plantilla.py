"""
Detección de plantilla (§7).

Como el emisor es un tercero, una desviación no es un caso raro que haya que
tolerar: es la señal de que su software se actualizó. Estos tests comprueban que
esa señal se produce y que NO se extrae nada de un documento desconocido.
"""

from __future__ import annotations

from geoportal.contextos.reportes.infrastructure.parser import plantilla

# Un documento mínimo que SÍ es la plantilla conocida: todos los títulos, el
# encabezado exacto y las 18 etiquetas.
BASE = [
    "Reporte de resultados — Aguajales",
    "Generado: 2026-05-05 23:32:32",
    *[
        titulo if i == 0 else titulo
        for i, titulo in enumerate([plantilla.TITULOS_SECCION[0]])
    ],
    "Carpeta de imágenes C:/x/DJI_202512180846_012_parinari-z1-v4",
    plantilla.TITULOS_SECCION[1],
    *[f"{c.etiqueta} 1" for c in plantilla.SECCION_2],
    plantilla.TITULOS_SECCION[2],
    *[f"{c.etiqueta} 1" for c in plantilla.SECCION_3],
    plantilla.TITULOS_SECCION[3],
    *[f"{c.etiqueta} 1" for c in plantilla.SECCION_4],
    plantilla.TITULOS_SECCION[4],
    plantilla.ENCABEZADO_TABLA,
    plantilla.TITULOS_SECCION[5],
]


def test_reconoce_la_plantilla_conocida():
    v = plantilla.detectar(BASE)
    assert v.reconocida, v.motivos
    assert v.template_version.startswith("tpl-")


def test_la_huella_es_estable_entre_documentos_del_mismo_emisor():
    """Dos vuelos distintos comparten template_version: la huella es de la
    ESTRUCTURA, no de los valores."""
    otro = [
        l.replace(" 1", " 999").replace("parinari-z1-v4", "parinari-z2-v7") for l in BASE
    ]
    assert plantilla.detectar(otro).template_version == plantilla.detectar(BASE).template_version


def test_rechaza_si_falta_una_seccion():
    sin_seccion_4 = [l for l in BASE if l != plantilla.TITULOS_SECCION[3]]
    v = plantilla.detectar(sin_seccion_4)
    assert not v.reconocida
    assert v.template_version is None
    assert any("faltan secciones" in m for m in v.motivos)


def test_rechaza_si_las_secciones_estan_desordenadas():
    desordenado = list(BASE)
    i, j = desordenado.index(plantilla.TITULOS_SECCION[1]), desordenado.index(
        plantilla.TITULOS_SECCION[2]
    )
    desordenado[i], desordenado[j] = desordenado[j], desordenado[i]
    v = plantilla.detectar(desordenado)
    assert not v.reconocida


def test_rechaza_una_columna_nueva_en_la_tabla():
    """El caso más peligroso: si el emisor añade una columna y no se detecta,
    cada valor se guardaría en el campo de al lado sin que nada fallara."""
    con_columna = [
        plantilla.ENCABEZADO_TABLA + " Confianza" if l == plantilla.ENCABEZADO_TABLA else l
        for l in BASE
    ]
    v = plantilla.detectar(con_columna)
    assert not v.reconocida
    assert any("encabezado" in m for m in v.motivos)


def test_rechaza_si_falta_una_etiqueta():
    sin_gsd = [l for l in BASE if not l.startswith("GSD")]
    v = plantilla.detectar(sin_gsd)
    assert not v.reconocida
    assert any("GSD" in m for m in v.motivos)


def test_rechaza_un_documento_vacio():
    v = plantilla.detectar([])
    assert not v.reconocida


def test_las_18_claves_son_las_de_claude_md():
    esperadas = {
        "total_imagenes",
        "imagenes_seleccionadas",
        "imagenes_procesadas_ok",
        "imagenes_con_fallo",
        "imagenes_pendientes",
        "seleccionadas_y_procesadas",
        "cobertura_media_pct",
        "cobertura_global_heatmap_pct",
        "area_acumulada_aguajal_m2",
        "area_aguajal_heatmap_m2",
        "area_cubierta_heatmap_m2",
        "arboles_aguaje_estimados",
        "imagenes_usadas_heatmap",
        "dispositivo",
        "modo_procesamiento",
        "gsd_cm_px",
        "area_por_arbol_m2",
        "altura_objeto_m",
    }
    assert {c.clave for c in plantilla.CAMPOS} == esperadas
