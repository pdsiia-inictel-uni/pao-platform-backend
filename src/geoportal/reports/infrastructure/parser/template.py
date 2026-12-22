"""Definition and detection of the report template."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

# --- Expected value type of each fact ---------------------------------------
INTEGER = "integer"
DECIMAL = "decimal"
TEXT = "text"


@dataclass(frozen=True)
class Field:
    """A fact of sections 2, 3 or 4, as it appears in the PDF."""

    pdf_label: str  # literal text in the document
    key: str  # fact_key in rag.summary_facts
    type: str
    unit: str | None = None


SECTION_2 = (
    Field("Total de imágenes", "total_images", INTEGER),
    Field("Imágenes seleccionadas", "selected_images", INTEGER),
    Field("Imágenes procesadas correctamente", "processed_images_ok", INTEGER),
    Field("Imágenes con fallo", "failed_images", INTEGER),
    Field("Imágenes pendientes", "pending_images", INTEGER),
    Field("Seleccionadas y procesadas", "selected_and_processed", INTEGER),
)

SECTION_3 = (
    Field("Cobertura media de imágenes seleccionadas", "mean_coverage_pct", DECIMAL, "%"),
    Field("Cobertura global aproximada por heatmap", "heatmap_global_coverage_pct", DECIMAL, "%"),
    Field("Área acumulada de aguajal", "accumulated_aguajal_area_m2", DECIMAL, "m²"),
    Field("Área de aguajal estimada por heatmap", "heatmap_aguajal_area_m2", DECIMAL, "m²"),
    Field("Área cubierta por heatmap", "heatmap_covered_area_m2", DECIMAL, "m²"),
    Field("Árboles de aguaje estimados", "estimated_aguaje_trees", INTEGER),
    Field("Imágenes usadas en heatmap", "heatmap_images_used", INTEGER),
)

SECTION_4 = (
    Field("Dispositivo", "device", TEXT),
    Field("Modo de procesamiento", "processing_mode", TEXT),
    Field("GSD", "gsd_cm_px", DECIMAL, "cm/px"),
    Field("Área por árbol de aguaje", "area_per_tree_m2", DECIMAL, "m²"),
    Field("Altura del objeto", "object_height_m", DECIMAL, "m"),
)

FIELDS: tuple[Field, ...] = SECTION_2 + SECTION_3 + SECTION_4

#: Section each fact belongs to (`processing`, `results` or `parameters`).
SECTION_OF = {**{f.key: "processing" for f in SECTION_2},
              **{f.key: "results" for f in SECTION_3},
              **{f.key: "parameters" for f in SECTION_4}}

# Section 1.
IMAGE_FOLDER_LABEL = "Carpeta de imágenes"

# Section 6.
ASSETS = (
    ("Heatmap visual", "heatmap_visual"),
    ("Raster de cobertura", "coverage_raster"),
    ("KML", "kml"),
    ("KMZ", "kmz"),
)

SECTION_TITLES = (
    "1. Información general",
    "2. Resumen del procesamiento",
    "3. Resultados globales",
    "4. Parámetros usados",
    "5. Detalle por imagen",
    "6. Archivos geoespaciales generados",
)

TABLE_HEADER = "ID Archivo Usar Estado Cobertura Área Árboles GPS"

DOCUMENT_TITLE = "Reporte de resultados"

_SECTION = re.compile(r"^\d+\.\s+\S")


@dataclass(frozen=True)
class Verdict:
    """Result of checking a document against the known template."""

    recognized: bool
    template_version: str | None
    reasons: tuple[str, ...] = ()


def _fingerprint(titles: list[str], header: str, labels: list[str]) -> str:
    """Stable fingerprint of the STRUCTURE (not of the values)."""
    canonical = "\n".join([*titles, header, *labels])
    return "tpl-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def detect(lines: list[str]) -> Verdict:
    """Checks the three conditions of the template and computes the structure fingerprint."""
    reasons: list[str] = []

    if not lines or DOCUMENT_TITLE not in lines[0]:
        reasons.append(
            f"the first line is not the expected title ({lines[0]!r})" if lines
            else "the document has no text"
        )

    # 1) The 6 section titles, present and IN ORDER.
    titles = [line for line in lines if _SECTION.match(line)]
    if titles != list(SECTION_TITLES):
        missing = [t for t in SECTION_TITLES if t not in titles]
        unexpected = [t for t in titles if t not in SECTION_TITLES]
        if missing:
            reasons.append(f"missing sections: {missing}")
        if unexpected:
            reasons.append(f"unexpected sections: {unexpected}")
        if not missing and not unexpected:
            reasons.append(f"the sections are out of order: {titles}")

    headers = [line for line in lines if line.strip() == TABLE_HEADER]
    if not headers:
        candidate = next((line for line in lines if line.startswith("ID ")), None)
        reasons.append(
            f"the table header does not match; found {candidate!r}" if candidate
            else "the header of the detail table was not found"
        )

    # 3) Every expected label of sections 2-4.
    present_labels = []
    for field in FIELDS:
        if any(line.startswith(field.pdf_label) for line in lines):
            present_labels.append(field.pdf_label)
        else:
            reasons.append(f"missing label {field.pdf_label!r}")

    if reasons:
        return Verdict(recognized=False, template_version=None, reasons=tuple(reasons))

    return Verdict(
        recognized=True,
        template_version=_fingerprint(titles, TABLE_HEADER, present_labels),
    )
