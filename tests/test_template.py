"""Template detection.

Since the issuer is a third party, a deviation is not a rare case to tolerate: it
is the signal that their software was updated. These tests check that the signal
is produced and that NOTHING is extracted from an unknown document.
"""

from __future__ import annotations

from geoportal.reports.infrastructure.parser import template

# A minimal document that IS the known template: every title, the exact header
# and the 18 labels.
BASE = [
    "Reporte de resultados — Aguajales",
    "Generado: 2026-05-05 23:32:32",
    template.SECTION_TITLES[0],
    "Carpeta de imágenes C:/x/DJI_202512180846_012_parinari-z1-v4",
    template.SECTION_TITLES[1],
    *[f"{f.pdf_label} 1" for f in template.SECTION_2],
    template.SECTION_TITLES[2],
    *[f"{f.pdf_label} 1" for f in template.SECTION_3],
    template.SECTION_TITLES[3],
    *[f"{f.pdf_label} 1" for f in template.SECTION_4],
    template.SECTION_TITLES[4],
    template.TABLE_HEADER,
    template.SECTION_TITLES[5],
]


def test_recognizes_the_known_template():
    v = template.detect(BASE)
    assert v.recognized, v.reasons
    assert v.template_version.startswith("tpl-")


def test_the_fingerprint_is_stable_between_documents_of_the_same_issuer():
    """Two different flights share template_version: the fingerprint is of the
    STRUCTURE, not of the values."""
    other = [line.replace(" 1", " 999").replace("parinari-z1-v4", "parinari-z2-v7")
             for line in BASE]
    assert template.detect(other).template_version == template.detect(BASE).template_version


def test_rejects_if_a_section_is_missing():
    without_section_4 = [line for line in BASE if line != template.SECTION_TITLES[3]]
    v = template.detect(without_section_4)
    assert not v.recognized
    assert v.template_version is None
    assert any("missing sections" in r for r in v.reasons)


def test_rejects_if_the_sections_are_out_of_order():
    shuffled = list(BASE)
    i, j = shuffled.index(template.SECTION_TITLES[1]), shuffled.index(template.SECTION_TITLES[2])
    shuffled[i], shuffled[j] = shuffled[j], shuffled[i]
    assert not template.detect(shuffled).recognized


def test_rejects_a_new_column_in_the_table():
    """The most dangerous case: if the issuer adds a column and it is not
    detected, every value would be stored in the neighbouring field without
    anything failing."""
    with_column = [template.TABLE_HEADER + " Confianza" if line == template.TABLE_HEADER else line
                   for line in BASE]
    v = template.detect(with_column)
    assert not v.recognized
    assert any("header" in r for r in v.reasons)


def test_rejects_if_a_label_is_missing():
    without_gsd = [line for line in BASE if not line.startswith("GSD")]
    v = template.detect(without_gsd)
    assert not v.recognized
    assert any("GSD" in r for r in v.reasons)


def test_rejects_an_empty_document():
    assert not template.detect([]).recognized


def test_the_18_keys():
    assert {f.key for f in template.FIELDS} == {
        "total_images", "selected_images", "processed_images_ok", "failed_images",
        "pending_images", "selected_and_processed", "mean_coverage_pct",
        "heatmap_global_coverage_pct", "accumulated_aguajal_area_m2",
        "heatmap_aguajal_area_m2", "heatmap_covered_area_m2", "estimated_aguaje_trees",
        "heatmap_images_used", "device", "processing_mode", "gsd_cm_px", "area_per_tree_m2",
        "object_height_m",
    }
