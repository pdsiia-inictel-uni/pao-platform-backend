"""Verificación de las cifras que escribe un modelo de lenguaje.

Que el modelo «solo use los datos» es una INSTRUCCIÓN, y un modelo pequeño
puede desobedecerla sin querer: redondear 63,63 a 64, escribir «unas 50
imágenes» donde había 46, o arrastrar un dígito. Ninguna de esas cosas rompe
nada visible: producen una frase bien redactada con un número equivocado.

Así que se comprueba. Se extraen todas las cifras del texto generado y se
contrastan con las que autoriza la fuente. Es deliberadamente ESTRICTO: el coste
de un falso rechazo es una frase más seca; el de un falso permiso, un dato falso.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# «77 288,57», «1.355,86», «46», «-4,614531». Los guardas impiden contar como
# cifras los dígitos de identificadores («parinari-z1-v4», «DJI_..._0164_V.JPG»).
_NUMERO = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:-?\d{1,3}(?:[   .]\d{3})+(?:,\d+)?|-?\d+(?:[.,]\d+)?)"
    r"(?![A-Za-z0-9_])"
)

_VAGUEDAD = re.compile(
    r"\b(?:aproximadamente|alrededor de|cerca de|mas o menos|más o menos"
    r"|unas?\s+\d+|unos\s+\d+|estimo|estimamos|creo que|probablemente|quiz[aá]s?)",
    re.IGNORECASE,
)


def _a_decimal(bruto: str) -> Decimal | None:
    limpio = re.sub(r"[   ]", "", bruto.strip())
    if "," in limpio:
        limpio = limpio.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", limpio):
        limpio = limpio.replace(".", "")
    try:
        return Decimal(limpio).normalize()
    except InvalidOperation:
        return None


def numeros_de(texto: str) -> set[Decimal]:
    """Todas las cifras de un texto, normalizadas a Decimal."""
    encontrados: set[Decimal] = set()
    for bruto in _NUMERO.findall(texto or ""):
        valor = _a_decimal(bruto)
        if valor is not None:
            encontrados.add(valor)
    return encontrados


def intrusas(texto: str, permitidas: set[Decimal]) -> list[str]:
    """Cifras del texto que no salen de la fuente."""
    return [format(n, "f") for n in sorted(numeros_de(texto) - permitidas)]


def formato_es(valor: Decimal | int | float) -> str:
    """77288.57 → «77 288,57»: el mismo formato que usa el propio reporte."""
    limpio = Decimal(str(valor)).normalize()
    if limpio == limpio.to_integral():
        limpio = limpio.quantize(Decimal(1))
    entero, _, decimales = format(limpio, "f").partition(".")
    signo = "-" if entero.startswith("-") else ""
    digitos = entero.lstrip("-")
    agrupado = ""
    for i, d in enumerate(digitos):
        if i > 0 and (len(digitos) - i) % 3 == 0:
            agrupado += " "
        agrupado += d
    return signo + agrupado + ("," + decimales if decimales else "")


def contiene_vaguedad(texto: str) -> list[str]:
    """Un dato exacto presentado como aproximado ya no describe lo que se calculó."""
    return [m.group(0) for m in _VAGUEDAD.finditer(texto or "")]
