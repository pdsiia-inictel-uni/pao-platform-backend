"""Redacción en prosa del resumen de un proyecto con el modelo local.

El modelo no calcula ni añade nada: reescribe una referencia correcta. Lo que
escribe se verifica (cifras y vaguedad) y, si no pasa, se entrega la referencia.
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any

from geoportal.compartido.application.excepciones import ModeloNoDisponible
from geoportal.compartido.domain.cifras import contiene_vaguedad, intrusas, numeros_de
from geoportal.compartido.infrastructure.ollama import Ollama
from geoportal.contextos.reportes.application.puertos import Redaccion

log = logging.getLogger(__name__)

SISTEMA = """Eres el asistente de un geoportal de aguajales de la Amazonía peruana.

Recibes HECHOS verificados sobre un proyecto y un TEXTO DE REFERENCIA correcto. Tu ÚNICA tarea es reescribir la referencia como un párrafo breve (de 2 a 4 oraciones), claro y profesional.

REGLAS ABSOLUTAS:
1. Usa SOLO los hechos. NO añadas lugares, ríos, distritos, fechas, cifras, especies, instituciones, causas ni recomendaciones que no estén en los hechos.
2. Copia las cifras EXACTAMENTE como aparecen, con su unidad. No redondees ni conviertas unidades.
3. NO uses «aproximadamente», «alrededor de», «unas» ni ninguna otra vaguedad.
4. Si los hechos dicen que el chat no está disponible, dilo y di qué falta para activarlo, tal como lo dice el estado del chat.
5. Sin preámbulos, sin títulos, sin listas y sin despedidas. Devuelve solo el párrafo.

Escribe en español de Perú, con tono profesional y directo."""

MAX_CARACTERES = 1200


def _limpiar(texto: str) -> str:
    texto = (texto or "").strip()
    for apertura, cierre in (('"', '"'), ("«", "»"), ("“", "”")):
        if len(texto) > 1 and texto.startswith(apertura) and texto.endswith(cierre):
            texto = texto[1:-1].strip()
    return texto


def verificar(texto: str, hechos: dict[str, Any], referencia: str) -> str | None:
    if not texto:
        return "el modelo respondió vacío"
    if len(texto) > MAX_CARACTERES:
        return "la redacción del modelo es demasiado larga"
    permitidas = numeros_de(referencia) | numeros_de(json.dumps(hechos, ensure_ascii=False))
    permitidas.add(Decimal(0))
    ajenas = intrusas(texto, permitidas)
    if ajenas:
        return "el modelo escribió cifras que no están en los datos: " + ", ".join(ajenas)
    if contiene_vaguedad(texto):
        return "el modelo presentó como aproximado un dato exacto"
    return None


class RedaccionOllama:
    """Implementa `RedaccionDeResumen`."""

    def __init__(self, ollama: Ollama) -> None:
        self._ollama = ollama

    def redactar(self, hechos: dict[str, Any], referencia: str) -> Redaccion:
        contexto = (f"HECHOS (json):\n{json.dumps(hechos, ensure_ascii=False, indent=1)}\n\n"
                    "TEXTO DE REFERENCIA (correcto pero seco; reescríbelo con mejor prosa sin "
                    f"cambiar ni una cifra ni añadir nada):\n{referencia}")
        try:
            texto = _limpiar(self._ollama.chat(
                [{"role": "system", "content": SISTEMA}, {"role": "user", "content": contexto}],
                temperatura=0.2, maximo=350, timeout=120))
        except ModeloNoDisponible as exc:
            log.warning("No se pudo redactar el resumen con el modelo: %s", exc)
            return Redaccion(referencia, False, True, "el modelo de lenguaje no está disponible")
        motivo = verificar(texto, hechos, referencia)
        if motivo:
            log.info("Resumen del modelo descartado: %s", motivo)
            return Redaccion(referencia, False, True, motivo)
        return Redaccion(texto, True, True, None)
