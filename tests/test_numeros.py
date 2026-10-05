"""El formato numérico español y, sobre todo, lo que NO debe aceptarse."""

from __future__ import annotations

from decimal import Decimal

import pytest

from geoportal.contextos.reportes.infrastructure.parser.numeros import normalizar_decimal, normalizar_entero, normalizar_gps


@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("1 355,86", Decimal("1355.86")),
        ("77 288,57", Decimal("77288.57")),
        ("101 055,29", Decimal("101055.29")),
        ("24,39", Decimal("24.39")),
        ("1,0100", Decimal("1.0100")),
        ("30,00", Decimal("30.00")),
        ("2 576", Decimal("2576")),
        ("154", Decimal("154")),
        ("0", Decimal("0")),
        ("-4,611699", Decimal("-4.611699")),
        ("  8,36  ", Decimal("8.36")),
        # Separador de millar no-ASCII: el generador podría cambiar de espacio
        # sin cambiar de plantilla.
        ("77\u00a0288,57", Decimal("77288.57")),  # NO-BREAK SPACE
        ("77\u202f288,57", Decimal("77288.57")),  # NARROW NO-BREAK SPACE
    ],
)
def test_acepta_el_formato_del_reporte(texto, esperado):
    assert normalizar_decimal(texto) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        # El campo corrupto real del fixture. Es LA razón de que este parser
        # sea estricto: un regex tolerante sacaría de aquí un «23,55» plausible.
        "pro2c3e,s5a5d %as",
        "pro2c3e,s5a5d",
        "-",  # «no se pudo medir»
        "",
        "   ",
        None,
        "N/A",
        "1.355,86",  # punto de millar: NO es el formato de este documento
        "1,355.86",  # formato inglés
        "1 55,86",  # grupo de millar mal formado
        "12,3,4",  # dos comas decimales
        "abc",
        "8,36 %",  # la unidad debe haberse retirado antes
    ],
)
def test_rechaza_todo_lo_demas(texto):
    assert normalizar_decimal(texto) is None


def test_entero_rechaza_valores_con_decimales():
    """Truncar «2 576,5» a 2576 ocultaría que el supuesto de columna entera falló."""
    assert normalizar_entero("2 576") == 2576
    assert normalizar_entero("2 576,0") == 2576
    assert normalizar_entero("2 576,5") is None


def test_gps_con_tres_comas():
    """La celda trae dos decimales y una coma separadora: split(',') no sirve."""
    assert normalizar_gps("-4,614531, -74,493067") == (
        Decimal("-4.614531"),
        Decimal("-74.493067"),
    )
    assert normalizar_gps("-4,611699, -74,492009") == (
        Decimal("-4.611699"),
        Decimal("-74.492009"),
    )


@pytest.mark.parametrize(
    "texto",
    ["-", "", None, "-4,614531", "-4,614531, -74,493067, 12", "a, b", "-4.614531, -74.493067"],
)
def test_gps_rechaza_celdas_que_no_son_un_par(texto):
    assert normalizar_gps(texto) is None
