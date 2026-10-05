"""
Definición y detección de la plantilla del reporte.

El PDF lo genera un software de terceros que no controlamos. Como la plantilla
es única, **cualquier desviación significa que el emisor se actualizó**: es una
alarma, no un caso a manejar con heurísticas (CLAUDE.md §7).

De ahí que este módulo solo sepa decir «es la plantilla conocida» o «no lo es».
No hay un modo degradado: extraer parcialmente de una plantilla desconocida
produce huecos silenciosos, y el chat responde con total confianza sobre datos
que faltan.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

# --- Tipos de valor esperados para cada hecho ------------------------------
ENTERO = "entero"
DECIMAL = "decimal"
TEXTO = "texto"


@dataclass(frozen=True)
class Campo:
    """Un hecho de las secciones 2, 3 o 4, tal como aparece en el PDF."""

    etiqueta: str  # texto literal en el documento
    clave: str  # fact_key en rag.summary_fact
    tipo: str
    unidad: str | None = None


# Las claves y el orden salen de CLAUDE.md §5. La `unidad` es conocimiento de
# plantilla, no del texto: si el valor llega corrupto seguimos sabiendo en qué
# se medía, y eso no es inventar nada.
SECCION_2 = (
    Campo("Total de imágenes", "total_imagenes", ENTERO),
    Campo("Imágenes seleccionadas", "imagenes_seleccionadas", ENTERO),
    Campo("Imágenes procesadas correctamente", "imagenes_procesadas_ok", ENTERO),
    Campo("Imágenes con fallo", "imagenes_con_fallo", ENTERO),
    Campo("Imágenes pendientes", "imagenes_pendientes", ENTERO),
    Campo("Seleccionadas y procesadas", "seleccionadas_y_procesadas", ENTERO),
)

SECCION_3 = (
    Campo("Cobertura media de imágenes seleccionadas", "cobertura_media_pct", DECIMAL, "%"),
    Campo("Cobertura global aproximada por heatmap", "cobertura_global_heatmap_pct", DECIMAL, "%"),
    Campo("Área acumulada de aguajal", "area_acumulada_aguajal_m2", DECIMAL, "m²"),
    Campo("Área de aguajal estimada por heatmap", "area_aguajal_heatmap_m2", DECIMAL, "m²"),
    Campo("Área cubierta por heatmap", "area_cubierta_heatmap_m2", DECIMAL, "m²"),
    Campo("Árboles de aguaje estimados", "arboles_aguaje_estimados", ENTERO),
    Campo("Imágenes usadas en heatmap", "imagenes_usadas_heatmap", ENTERO),
)

SECCION_4 = (
    Campo("Dispositivo", "dispositivo", TEXTO),
    Campo("Modo de procesamiento", "modo_procesamiento", TEXTO),
    Campo("GSD", "gsd_cm_px", DECIMAL, "cm/px"),
    Campo("Área por árbol de aguaje", "area_por_arbol_m2", DECIMAL, "m²"),
    Campo("Altura del objeto", "altura_objeto_m", DECIMAL, "m"),
)

CAMPOS: tuple[Campo, ...] = SECCION_2 + SECCION_3 + SECCION_4

# Sección 1. Solo la carpeta de imágenes es utilizable: las otras dos vienen
# truncadas con «…» y no son rutas reales (§2).
ETIQUETA_CARPETA_IMAGENES = "Carpeta de imágenes"

# Sección 6.
ASSETS = (
    ("Heatmap visual", "heatmap_visual"),
    ("Raster de cobertura", "raster_cobertura"),
    ("KML", "kml"),
    ("KMZ", "kmz"),
)

TITULOS_SECCION = (
    "1. Información general",
    "2. Resumen del procesamiento",
    "3. Resultados globales",
    "4. Parámetros usados",
    "5. Detalle por imagen",
    "6. Archivos geoespaciales generados",
)

ENCABEZADO_TABLA = "ID Archivo Usar Estado Cobertura Área Árboles GPS"

TITULO_DOCUMENTO = "Reporte de resultados"

_RE_SECCION = re.compile(r"^\d+\.\s+\S")


@dataclass(frozen=True)
class Veredicto:
    """Resultado de contrastar un documento contra la plantilla conocida."""

    reconocida: bool
    template_version: str | None
    motivos: tuple[str, ...] = ()


def _huella(titulos: list[str], encabezado: str, etiquetas: list[str]) -> str:
    """Huella estable de la ESTRUCTURA (no de los valores).

    Dos reportes de vuelos distintos comparten `template_version`; un reporte
    emitido por una versión nueva del software no.
    """
    canonico = "\n".join([*titulos, encabezado, *etiquetas])
    return "tpl-" + hashlib.sha256(canonico.encode("utf-8")).hexdigest()[:16]


def detectar(lineas: list[str]) -> Veredicto:
    """Verifica las tres condiciones de §7 y calcula la huella de estructura."""
    motivos: list[str] = []

    if not lineas or TITULO_DOCUMENTO not in lineas[0]:
        motivos.append(
            f"la primera línea no es el título esperado "
            f"({lineas[0]!r} si existe)" if lineas else "el documento no tiene texto"
        )

    # 1) Los 6 títulos de sección, presentes y EN ORDEN.
    titulos = [l for l in lineas if _RE_SECCION.match(l)]
    if titulos != list(TITULOS_SECCION):
        faltan = [t for t in TITULOS_SECCION if t not in titulos]
        sobran = [t for t in titulos if t not in TITULOS_SECCION]
        if faltan:
            motivos.append(f"faltan secciones: {faltan}")
        if sobran:
            motivos.append(f"secciones inesperadas: {sobran}")
        if not faltan and not sobran:
            motivos.append(f"las secciones están desordenadas: {titulos}")

    # 2) El encabezado de la tabla, EXACTO. Si el emisor añade o renombra una
    #    columna, el desplazamiento haría que cada valor se guardara en el campo
    #    de al lado sin que nada fallara visiblemente.
    encabezados = [l for l in lineas if l.strip() == ENCABEZADO_TABLA]
    if not encabezados:
        candidato = next((l for l in lineas if l.startswith("ID ")), None)
        motivos.append(
            f"el encabezado de la tabla no coincide; se encontró {candidato!r}"
            if candidato
            else "no se encontró el encabezado de la tabla de detalle"
        )

    # 3) Todas las etiquetas esperadas de las secciones 2-4.
    etiquetas_presentes = []
    for campo in CAMPOS:
        if any(l.startswith(campo.etiqueta) for l in lineas):
            etiquetas_presentes.append(campo.etiqueta)
        else:
            motivos.append(f"falta la etiqueta {campo.etiqueta!r}")

    if motivos:
        return Veredicto(reconocida=False, template_version=None, motivos=tuple(motivos))

    return Veredicto(
        reconocida=True,
        template_version=_huella(titulos, ENCABEZADO_TABLA, etiquetas_presentes),
    )
