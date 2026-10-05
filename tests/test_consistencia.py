"""
Validaciones cruzadas de ingesta (§6) y comportamiento ante plantilla desconocida.

Se ejercitan sobre PDFs sintéticos generados en memoria: sin ellos no habría
forma de probar el camino de fallo hasta que llegara un PDF roto de verdad.
"""

from __future__ import annotations

import zlib
from pathlib import Path

from geoportal.contextos.reportes.infrastructure.parser import parsear, plantilla
from geoportal.contextos.reportes.infrastructure.parser.modelos import CodigoAdvertencia, CodigoError


def _pdf_de_una_pagina(lineas: list[str]) -> bytes:
    """PDF mínimo y válido con una línea de texto por entrada.

    Se escribe a mano en lugar de traer reportlab: una dependencia de test que
    solo sirve para fabricar un PDF de juguete no se paga sola. Usa Helvetica
    con WinAnsiEncoding, suficiente para el subconjunto de caracteres que estos
    tests necesitan.
    """
    contenido = ["BT /F1 9 Tf 12 TL 40 800 Td"]
    for l in lineas:
        escapado = l.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        contenido.append(f"({escapado}) Tj T*")
    contenido.append("ET")
    flujo = "\n".join(contenido).encode("cp1252", errors="replace")
    comprimido = zlib.compress(flujo)

    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length "
        + str(len(comprimido)).encode()
        + b" /Filter /FlateDecode >>\nstream\n"
        + comprimido
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]

    salida = bytearray(b"%PDF-1.4\n")
    desplazamientos = []
    for i, cuerpo in enumerate(objetos, start=1):
        desplazamientos.append(len(salida))
        salida += f"{i} 0 obj\n".encode() + cuerpo + b"\nendobj\n"

    inicio_xref = len(salida)
    salida += f"xref\n0 {len(objetos) + 1}\n".encode()
    salida += b"0000000000 65535 f \n"
    for off in desplazamientos:
        salida += f"{off:010d} 00000 n \n".encode()
    salida += (
        f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{inicio_xref}\n%%EOF\n"
    ).encode()
    return bytes(salida)


def _lineas_base(
    *,
    total: int = 2,
    ok: int = 1,
    fallo: int = 1,
    filas: list[str] | None = None,
    fecha_carpeta: str = "202512180846",
) -> list[str]:
    """Un reporte completo y bien formado, del que cada test rompe una cosa.

    El PDF sintético usa WinAnsi (cp1252), que cubre «á», «í» y «²»: basta para
    reproducir las etiquetas y unidades reales de la plantilla.
    """
    valores = {
        "total_imagenes": total,
        "imagenes_procesadas_ok": ok,
        "imagenes_con_fallo": fallo,
    }
    if filas is None:
        filas = [
            "0 DJI_20251218091628_0001_V.JPG Sí OK 8,36 % 178,04 m² 6 -4,611699, -74,492009",
            "1 DJI_20251218091629_0003_V.JPG Sí Fallo - - - -4,611737, -74,492002",
        ]

    lineas = [
        "Reporte de resultados - Aguajales",
        "Generado: 2026-05-05 23:32:32",
        plantilla.TITULOS_SECCION[0],
        f"{plantilla.ETIQUETA_CARPETA_IMAGENES} C:/x/DJI_{fecha_carpeta}_012_parinari-z1-v4",
        plantilla.TITULOS_SECCION[1],
    ]
    for c in plantilla.SECCION_2:
        lineas.append(f"{c.etiqueta} {valores.get(c.clave, 0)}")
    lineas.append(plantilla.TITULOS_SECCION[2])
    for c in plantilla.SECCION_3:
        lineas.append(f"{c.etiqueta} 1{(' ' + c.unidad) if c.unidad else ''}")
    lineas.append(plantilla.TITULOS_SECCION[3])
    for c in plantilla.SECCION_4:
        lineas.append(f"{c.etiqueta} 1{(' ' + c.unidad) if c.unidad else ''}")
    lineas += [plantilla.TITULOS_SECCION[4], plantilla.ENCABEZADO_TABLA, *filas]
    lineas += [
        plantilla.TITULOS_SECCION[5],
        "Heatmap visual heatmap_cobertura_visual.png",
        "Raster de cobertura heatmap_cobertura_pct.tif",
        "KML heatmap_cobertura.kml",
        "KMZ heatmap_cobertura.kmz",
    ]
    return lineas


def _parsear(lineas: list[str], tmp_path: Path):
    ruta = tmp_path / "sintetico.pdf"
    ruta.write_bytes(_pdf_de_una_pagina(lineas))
    return parsear(ruta)


# --------------------------------------------------------------------------
def test_el_pdf_sintetico_es_legible_y_consistente(tmp_path):
    """Control del propio andamiaje: si esto falla, los demás tests no valen."""
    r = _parsear(_lineas_base(), tmp_path)
    assert r.status == "READY", r.error_message
    assert len(r.image_results) == 2
    assert [w.codigo for w in r.warnings] == []


def test_avisa_si_el_resumen_y_la_tabla_no_cuentan_lo_mismo(tmp_path):
    r = _parsear(_lineas_base(total=99, ok=98), tmp_path)
    assert r.status == "READY"  # no es fatal: los datos siguen sirviendo
    codigos = [w.codigo for w in r.warnings]
    assert codigos.count(CodigoAdvertencia.INCONSISTENCIA_CONTEO) == 2
    detalles = {w.detalle["fact_key"]: w.detalle for w in r.warnings}
    assert detalles["total_imagenes"] == {
        "fact_key": "total_imagenes",
        "declarado": 99,
        "contado": 2,
    }


def test_no_corrige_el_conteo_declarado(tmp_path):
    """Se conservan AMBOS. Elegir en silencio a cuál creer hace indetectable el error."""
    r = _parsear(_lineas_base(total=99), tmp_path)
    assert r.hecho("total_imagenes").numeric_value == 99
    assert len(r.image_results) == 2


def test_avisa_si_la_fecha_de_la_carpeta_no_coincide_con_los_archivos(tmp_path):
    r = _parsear(_lineas_base(fecha_carpeta="202601010000"), tmp_path)
    avisos = [w for w in r.warnings if w.codigo == CodigoAdvertencia.FECHA_DISCREPANTE]
    assert len(avisos) == 1
    assert avisos[0].detalle["encontradas"] == ["20251218"]


# --------------------------------------------------------------------------
#  §7 — plantilla desconocida: FALLAR, no extraer a medias
# --------------------------------------------------------------------------
def test_plantilla_desconocida_no_extrae_nada(tmp_path):
    lineas = [l for l in _lineas_base() if l != plantilla.TITULOS_SECCION[3]]
    r = _parsear(lineas, tmp_path)

    assert r.status == "FAILED"
    assert r.error_code == CodigoError.PLANTILLA_DESCONOCIDA
    assert "faltan secciones" in r.error_message
    # Nada de extracción parcial: datos incompletos silenciosos son peores que
    # ningún dato, porque el chat respondería con total confianza sobre huecos.
    assert r.summary_facts == []
    assert r.image_results == []
    assert r.assets == []
    assert r.vuelo is None
    # Pero el texto crudo SÍ se conserva, para poder diagnosticar el cambio.
    assert "Reporte de resultados" in r.raw_text


def test_una_columna_nueva_hace_fallar_la_ingesta(tmp_path):
    lineas = [
        plantilla.ENCABEZADO_TABLA + " Confianza" if l == plantilla.ENCABEZADO_TABLA else l
        for l in _lineas_base()
    ]
    r = _parsear(lineas, tmp_path)
    assert r.status == "FAILED"
    assert r.error_code == CodigoError.PLANTILLA_DESCONOCIDA


def test_un_archivo_que_no_es_pdf_falla_limpiamente(tmp_path):
    ruta = tmp_path / "no-es.pdf"
    ruta.write_bytes(b"esto no es un PDF")
    r = parsear(ruta)
    assert r.status == "FAILED"
    assert r.error_code == CodigoError.PDF_ILEGIBLE
    assert r.error_message


def test_un_archivo_inexistente_falla_limpiamente(tmp_path):
    r = parsear(tmp_path / "no-existe.pdf")
    assert r.status == "FAILED"
    assert r.error_code == CodigoError.PDF_ILEGIBLE
