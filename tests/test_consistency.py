"""Cross validations of the ingestion and behaviour with an unknown template.

They are exercised on synthetic PDFs generated in memory: without them there
would be no way to test the failure path until a really broken PDF arrived.
"""

from __future__ import annotations

import zlib
from pathlib import Path

from geoportal.reports.infrastructure.parser import ErrorCode, WarningCode, parse, template


def _one_page_pdf(lines: list[str]) -> bytes:
    """Minimal valid PDF with one line of text per entry.

    Written by hand instead of bringing reportlab: a test dependency that only
    serves to build a toy PDF does not pay for itself. It uses Helvetica with
    WinAnsiEncoding, enough for the subset of characters these tests need.
    """
    content = ["BT /F1 9 Tf 12 TL 40 800 Td"]
    for line in lines:
        escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        content.append(f"({escaped}) Tj T*")
    content.append("ET")
    stream = "\n".join(content).encode("cp1252", errors="replace")
    compressed = zlib.compress(stream)

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length "
        + str(len(compressed)).encode()
        + b" /Filter /FlateDecode >>\nstream\n"
        + compressed
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]

    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"

    xref_start = len(output)
    output += f"xref\n0 {len(objects) + 1}\n".encode()
    output += b"0000000000 65535 f \n"
    for off in offsets:
        output += f"{off:010d} 00000 n \n".encode()
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF\n"
    ).encode()
    return bytes(output)


def _base_lines(
    *,
    total: int = 2,
    ok: int = 1,
    failed: int = 1,
    rows: list[str] | None = None,
    folder_date: str = "202512180846",
) -> list[str]:
    """A complete and well formed report, of which each test breaks one thing.

    The synthetic PDF uses WinAnsi (cp1252), which covers «á», «í» and «²»: enough
    to reproduce the real labels and units of the template.
    """
    values = {
        "total_images": total,
        "processed_images_ok": ok,
        "failed_images": failed,
    }
    if rows is None:
        rows = [
            "0 DJI_20251218091628_0001_V.JPG Sí OK 8,36 % 178,04 m² 6 -4,611699, -74,492009",
            "1 DJI_20251218091629_0003_V.JPG Sí Fallo - - - -4,611737, -74,492002",
        ]

    lines = [
        "Reporte de resultados - Aguajales",
        "Generado: 2026-05-05 23:32:32",
        template.SECTION_TITLES[0],
        f"{template.IMAGE_FOLDER_LABEL} C:/x/DJI_{folder_date}_012_parinari-z1-v4",
        template.SECTION_TITLES[1],
    ]
    for f in template.SECTION_2:
        lines.append(f"{f.pdf_label} {values.get(f.key, 0)}")
    lines.append(template.SECTION_TITLES[2])
    for f in template.SECTION_3:
        lines.append(f"{f.pdf_label} 1{(' ' + f.unit) if f.unit else ''}")
    lines.append(template.SECTION_TITLES[3])
    for f in template.SECTION_4:
        lines.append(f"{f.pdf_label} 1{(' ' + f.unit) if f.unit else ''}")
    lines += [template.SECTION_TITLES[4], template.TABLE_HEADER, *rows]
    lines += [
        template.SECTION_TITLES[5],
        "Heatmap visual heatmap_cobertura_visual.png",
        "Raster de cobertura heatmap_cobertura_pct.tif",
        "KML heatmap_cobertura.kml",
        "KMZ heatmap_cobertura.kmz",
    ]
    return lines


def _parse(lines: list[str], tmp_path: Path):
    path = tmp_path / "synthetic.pdf"
    path.write_bytes(_one_page_pdf(lines))
    return parse(path)


# --------------------------------------------------------------------------
def test_the_synthetic_pdf_is_readable_and_consistent(tmp_path):
    """Control of the scaffolding itself: if this fails, the other tests are worthless."""
    r = _parse(_base_lines(), tmp_path)
    assert r.status == "READY", r.error_message
    assert len(r.image_results) == 2
    assert [w.code for w in r.warnings] == []


def test_warns_if_the_summary_and_the_table_do_not_count_the_same(tmp_path):
    r = _parse(_base_lines(total=99, ok=98), tmp_path)
    assert r.status == "READY"  # not fatal: the data is still useful
    codes = [w.code for w in r.warnings]
    assert codes.count(WarningCode.COUNT_MISMATCH) == 2
    details = {w.detail["fact_key"]: w.detail for w in r.warnings}
    assert details["total_images"] == {"fact_key": "total_images", "declared": 99, "counted": 2}


def test_does_not_correct_the_declared_count(tmp_path):
    """BOTH are kept. Silently choosing which one to believe makes the error undetectable."""
    r = _parse(_base_lines(total=99), tmp_path)
    assert r.fact("total_images").numeric_value == 99
    assert len(r.image_results) == 2


def test_warns_if_the_folder_date_does_not_match_the_files(tmp_path):
    r = _parse(_base_lines(folder_date="202601010000"), tmp_path)
    warnings = [w for w in r.warnings if w.code == WarningCode.DATE_MISMATCH]
    assert len(warnings) == 1
    assert warnings[0].detail["found"] == ["20251218"]


# --------------------------------------------------------------------------
#  Unknown template: FAIL, do not extract halfway
# --------------------------------------------------------------------------
def test_unknown_template_extracts_nothing(tmp_path):
    lines = [line for line in _base_lines() if line != template.SECTION_TITLES[3]]
    r = _parse(lines, tmp_path)

    assert r.status == "FAILED"
    assert r.error_code == ErrorCode.UNKNOWN_TEMPLATE
    assert "missing sections" in r.error_message
    # No partial extraction: silent incomplete data is worse than no data,
    # because the chat would answer with full confidence about gaps.
    assert r.summary_facts == []
    assert r.image_results == []
    assert r.assets == []
    assert r.flight is None
    # But the raw text IS kept, to be able to diagnose the change.
    assert "Reporte de resultados" in r.raw_text


def test_a_new_column_makes_the_ingestion_fail(tmp_path):
    lines = [
        template.TABLE_HEADER + " Confianza" if line == template.TABLE_HEADER else line
        for line in _base_lines()
    ]
    r = _parse(lines, tmp_path)
    assert r.status == "FAILED"
    assert r.error_code == ErrorCode.UNKNOWN_TEMPLATE


def test_a_file_that_is_not_a_pdf_fails_cleanly(tmp_path):
    path = tmp_path / "not.pdf"
    path.write_bytes(b"this is not a PDF")
    r = parse(path)
    assert r.status == "FAILED"
    assert r.error_code == ErrorCode.UNREADABLE_PDF
    assert r.error_message


def test_a_missing_file_fails_cleanly(tmp_path):
    r = parse(tmp_path / "does-not-exist.pdf")
    assert r.status == "FAILED"
    assert r.error_code == ErrorCode.UNREADABLE_PDF
