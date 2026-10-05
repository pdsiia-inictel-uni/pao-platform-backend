"""
Casos de la tabla de detalle que el fixture actual no contiene.

El PDF real no trae ninguna fila `Pendiente`, ningún `Usar = No` ni ninguna
coordenada ausente. Esas ramas existen en el esquema, así que se prueban aquí
sobre líneas construidas a mano — no para inflar la cobertura, sino porque el
segundo PDF real puede traerlas y no queremos descubrirlo en producción.
"""

from __future__ import annotations

from decimal import Decimal

from geoportal.contextos.reportes.infrastructure.parser.modelos import CodigoAdvertencia
from geoportal.contextos.reportes.infrastructure.parser.parser import _Acumulador, _extraer_imagenes


def extraer(*lineas: str):
    acc = _Acumulador()
    return _extraer_imagenes(list(lineas), acc), acc.warnings


def test_fila_pendiente():
    filas, avisos = extraer("7 DJI_20251218091628_0008_V.JPG Sí Pendiente - - - -")
    assert len(filas) == 1
    f = filas[0]
    assert f.estado == "PENDIENTE"
    assert (f.cobertura_pct, f.area_m2, f.arboles_count) == (None, None, None)
    assert (f.lat, f.lon) == (None, None)
    assert avisos == []


def test_usar_no():
    filas, _ = extraer("3 DJI_20251218091628_0004_V.JPG No OK 1,00 % 2,00 m² 1 -4,6, -74,4")
    assert filas[0].usar is False


def test_fila_ok_sin_coordenada_avisa_pero_conserva_las_medidas():
    filas, avisos = extraer("9 DJI_20251218091628_0010_V.JPG Sí OK 5,00 % 10,00 m² 2 -")
    f = filas[0]
    assert f.cobertura_pct == Decimal("5.00")
    assert (f.lat, f.lon) == (None, None)
    assert avisos == []  # «-» es ausencia declarada, no una coordenada ilegible


def test_coordenada_corrupta_avisa_y_no_inventa():
    filas, avisos = extraer("9 DJI_20251218091628_0010_V.JPG Sí OK 5,00 % 10,00 m² 2 xx, yy")
    assert (filas[0].lat, filas[0].lon) == (None, None)
    assert [w.codigo for w in avisos] == [CodigoAdvertencia.GPS_ILEGIBLE]


def test_medida_corrupta_en_una_fila_ok_va_a_null():
    filas, avisos = extraer(
        "9 DJI_20251218091628_0010_V.JPG Sí OK 5a,b0 % 10,00 m² 2 -4,6, -74,4"
    )
    assert filas[0].cobertura_pct is None
    assert filas[0].area_m2 == Decimal("10.00")  # las demás sobreviven
    assert [w.codigo for w in avisos] == [CodigoAdvertencia.CAMPO_ILEGIBLE]


def test_el_encabezado_se_descarta_aunque_se_repita():
    from geoportal.contextos.reportes.infrastructure.parser import plantilla

    filas, avisos = extraer(
        plantilla.ENCABEZADO_TABLA,
        "0 DJI_20251218091628_0001_V.JPG Sí OK 1,00 % 2,00 m² 1 -4,6, -74,4",
        plantilla.ENCABEZADO_TABLA,
        "1 DJI_20251218091629_0003_V.JPG Sí Fallo - - - -4,6, -74,4",
        plantilla.ENCABEZADO_TABLA,
    )
    assert [f.image_index for f in filas] == [0, 1]
    assert avisos == []


def test_las_filas_se_ordenan_por_indice_no_por_aparicion():
    filas, _ = extraer(
        "5 DJI_20251218091628_0006_V.JPG Sí OK 1,00 % 2,00 m² 1 -4,6, -74,4",
        "2 DJI_20251218091628_0003_V.JPG Sí OK 1,00 % 2,00 m² 1 -4,6, -74,4",
    )
    assert [f.image_index for f in filas] == [2, 5]


def test_un_indice_repetido_no_duplica_la_fila():
    filas, avisos = extraer(
        "5 DJI_20251218091628_0006_V.JPG Sí OK 1,00 % 2,00 m² 1 -4,6, -74,4",
        "5 DJI_20251218091628_0099_V.JPG Sí OK 9,00 % 9,00 m² 9 -4,6, -74,4",
    )
    assert len(filas) == 1
    assert filas[0].filename == "DJI_20251218091628_0006_V.JPG"
    assert [w.codigo for w in avisos] == [CodigoAdvertencia.FILA_NO_RECONOCIDA]


def test_una_unidad_distinta_no_se_guarda_en_silencio():
    """Si el emisor cambiara m² por hectáreas, la fila debe rechazarse, no
    guardarse con el número en el campo equivocado."""
    filas, avisos = extraer("9 DJI_20251218091628_0010_V.JPG Sí OK 5,00 % 10,00 ha 2 -4,6, -74,4")
    assert filas == []
    assert [w.codigo for w in avisos] == [CodigoAdvertencia.FILA_NO_RECONOCIDA]
