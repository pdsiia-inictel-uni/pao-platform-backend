"""
Normalización del formato numérico español del reporte.

El documento escribe los números como «1 355,86» y «2 576»: coma decimal y
espacio como separador de millares. Este módulo los convierte a `Decimal`/`int`
o devuelve `None`. Nunca devuelve un valor aproximado ni «lo más parecido»:
un número mal reconstruido es indistinguible de uno correcto río abajo.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# Cuál de los espacios Unicode use el generador para separar millares depende de
# su motor de composición, y no lo controlamos. Se aceptan todos los que un
# compositor puede emitir: tratar un U+00A0 como carácter desconocido convertiría
# «77 288,57» en un campo ilegible sin que nada estuviera realmente mal.
ESPACIOS_DE_MILLAR = (
    "\u0020"  # espacio normal - el que usa este generador
    "\u00a0"  # NO-BREAK SPACE
    "\u202f"  # NARROW NO-BREAK SPACE - el que recomienda el SI
    "\u2009"  # THIN SPACE
    "\u2007"  # FIGURE SPACE
)

_SEP = f"[{ESPACIOS_DE_MILLAR}]"

# Deliberadamente ESTRICTO. Solo dígitos, separadores de millar bien colocados y
# una única coma decimal.
#
# Es la línea que separa «1 355,86» de «pro2c3e,s5a5d». La tentación aquí es
# escribir un patrón tolerante que «rescate» los dígitos de una cadena sucia;
# eso es exactamente lo que produce un número plausible a partir de basura, y el
# encargo (§2, trampa 3) es lo contrario: si no hay confianza, NULL.
_NUMERO = re.compile(
    rf"""^[+-]?(?:
            \d{{1,3}}(?:{_SEP}\d{{3}})+   # con separador de millar: 77 288
          | \d+                           # sin él: 154, 2576
        )
        (?:,\d+)?$""",
    re.VERBOSE,
)


def normalizar_decimal(texto: str | None) -> Decimal | None:
    """Convierte «1 355,86» en Decimal('1355.86'). `None` si no es un número limpio."""
    if texto is None:
        return None
    limpio = texto.strip()
    if not limpio or not _NUMERO.match(limpio):
        return None
    for espacio in ESPACIOS_DE_MILLAR:
        limpio = limpio.replace(espacio, "")
    try:
        return Decimal(limpio.replace(",", "."))
    except InvalidOperation:  # pragma: no cover — el regex ya lo impide
        return None


def normalizar_entero(texto: str | None) -> int | None:
    """Convierte «2 576» en 2576. `None` si no es un entero limpio.

    Un valor con parte decimal se rechaza en lugar de truncarse: si el reporte
    trae «2 576,5» árboles, el supuesto de que la columna es entera ya no se
    sostiene y truncar lo ocultaría.
    """
    valor = normalizar_decimal(texto)
    if valor is None or valor != valor.to_integral_value():
        return None
    return int(valor)


# Latitud y longitud en una sola celda: «-4,614531, -74,493067». Hay TRES comas
# en la cadena (dos decimales y una separadora), así que un `split(",")` produce
# cuatro trozos y no dos. El anclaje ^...$ obliga a que la celda entera encaje.
_GPS = re.compile(
    rf"^([+-]?\d+,\d+){_SEP}*,{_SEP}*([+-]?\d+,\d+)$"
)


def normalizar_gps(texto: str | None) -> tuple[Decimal, Decimal] | None:
    """Devuelve (lat, lon) o `None` si la celda no es un par de coordenadas.

    No valida el rango geográfico: eso es competencia del dominio, no del
    formato. Aquí solo se decide si la celda dice un par de números o no.
    """
    if texto is None:
        return None
    m = _GPS.match(texto.strip())
    if not m:
        return None
    lat = normalizar_decimal(m.group(1))
    lon = normalizar_decimal(m.group(2))
    if lat is None or lon is None:  # pragma: no cover — el regex ya lo impide
        return None
    return lat, lon
