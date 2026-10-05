"""Volcado del reporte a JSON.

Los decimales se serializan como CADENA, no como `float`. `77288.57` en coma
flotante binaria no es 77288,57, y este módulo alimenta agregaciones de área que
se comparan con las del PDF. La conversión a `NUMERIC` la hace el driver de
PostgreSQL en la FASE 2, sin pasar por `float` en ningún punto.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from .modelos import Reporte


def _plano(valor: Any) -> Any:
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, datetime):
        return valor.isoformat(sep=" ")
    if isinstance(valor, date):
        return valor.isoformat()
    raise TypeError(f"no serializable: {type(valor).__name__}")


def a_dict(reporte: Reporte, *, incluir_raw_text: bool = False) -> dict[str, Any]:
    """El `raw_text` completo sí va a la base de datos (§5, red de seguridad),
    pero no al JSON por defecto: multiplicaría por veinte el tamaño del volcado
    que se usa para inspeccionar y comparar."""
    datos = asdict(reporte)
    if not incluir_raw_text:
        datos.pop("raw_text", None)
    return datos


def a_json(reporte: Reporte, *, incluir_raw_text: bool = False, indent: int = 2) -> str:
    return json.dumps(
        a_dict(reporte, incluir_raw_text=incluir_raw_text),
        default=_plano,
        ensure_ascii=False,
        indent=indent,
    )
