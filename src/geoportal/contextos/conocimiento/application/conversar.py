"""Caso de uso: conversar sobre el PDF de un vuelo con búsqueda semántica.

  1. La pregunta se convierte en vector y se recuperan los fragmentos del
     reporte DE ESE VUELO más cercanos (pgvector, distancia coseno).
  2. Si ninguno es suficientemente cercano, se responde que la información no
     está en el reporte, sin llamar al modelo.
  3. El modelo redacta SOLO con esos fragmentos, citándolos ([F1], [F2]…), y la
     respuesta llega token a token.
  4. Se verifica: toda cifra de la respuesta debe estar en los fragmentos
     recuperados. Si no, la redacción se descarta y se entregan los pasajes del
     reporte tal cual. Lo mismo si el modelo no responde.

El chat solo existe sobre un PDF confirmado, extraído e indexado: la regla la
aplica el backend (409), no el navegador.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

from geoportal.compartido.application.excepciones import ModeloNoDisponible
from geoportal.compartido.domain.cifras import contiene_vaguedad, intrusas, numeros_de
from geoportal.contextos.conocimiento.application.puertos import (
    Acierto,
    Conversaciones,
    Embeddings,
    IndiceVectorial,
    Redactor,
)

log = logging.getLogger(__name__)

NO_ESTA = "Esa información no está en el reporte."

SISTEMA = """Eres el asistente de consulta del REPORTE PDF de un vuelo de dron sobre aguajales de la Amazonía peruana. Respondes SOLO con la información de los FRAGMENTOS del reporte que recibes. Los fragmentos vienen ordenados del más al menos relevante para la pregunta: casi siempre la respuesta está en [F1] o [F2]; ignora los que no tengan que ver con la pregunta.

REGLAS ABSOLUTAS:
1. Si la respuesta no está en los fragmentos, responde exactamente: «Esa información no está en el reporte.»
2. Copia las cifras EXACTAMENTE como aparecen en los fragmentos, con su unidad. No calcules, no sumes, no promedies, no redondees.
3. Si un fragmento dice que un dato es ILEGIBLE, di que venía corrupto en el reporte y no se pudo leer. Nunca propongas un valor.
4. Una imagen con FALLO no tiene medidas: no digas que tiene cero.
5. No uses «aproximadamente», «alrededor de», «unas» ni otras vaguedades.
6. Al final de cada afirmación cita el fragmento del que sale, así: [F2].
7. Responde en español, en 1 a 4 oraciones, sin preámbulos ni despedidas."""

# «[F2]», «[F1, F3]» o «[F1][F3]»: basta con el rótulo F<n> como palabra.
_REFERENCIA = re.compile(r"(?<![A-Za-z0-9])F(\d{1,2})(?!\d)")
_ETIQUETAS = {"VUELO": "Datos del vuelo", "RESUMEN": "Resumen", "IMAGEN": "Fila de la tabla",
              "ARCHIVOS": "Archivos generados", "PAGINA": "Texto de la página"}


def _rotulo(i: int, a: Acierto) -> str:
    donde = []
    if a.pagina:
        donde.append(f"página {a.pagina}")
    if a.image_index is not None:
        donde.append(f"imagen {a.image_index}")
    sufijo = f", {', '.join(donde)}" if donde else ""
    return f"[F{i}] ({_ETIQUETAS.get(a.tipo, a.tipo)}: {a.titulo}{sufijo})"


def fuentes_dto(aciertos: list[Acierto]) -> list[dict[str, Any]]:
    return [{
        "ref": f"F{i}",
        "tipo": a.tipo,
        "titulo": a.titulo,
        "pagina": a.pagina,
        "imageIndex": a.image_index,
        "similitud": round(max(0.0, 1.0 - a.distancia), 3),
        "extracto": a.texto if len(a.texto) <= 400 else a.texto[:400].rstrip() + "…",
        "lat": a.metadatos.get("lat"),
        "lon": a.metadatos.get("lon"),
    } for i, a in enumerate(aciertos, start=1)]


def cifras_permitidas(pregunta: str, aciertos: list[Acierto]) -> set[Decimal]:
    permitidas = set(numeros_de(pregunta))
    for a in aciertos:
        permitidas |= numeros_de(a.texto)
        permitidas |= numeros_de(a.titulo)
        if a.pagina:
            permitidas.add(Decimal(a.pagina))
        if a.image_index is not None:
            permitidas.add(Decimal(a.image_index))
    # Ordinales de una enumeración y el cero.
    permitidas |= {Decimal(i) for i in range(len(aciertos) + 1)}
    return permitidas


def respuesta_extractiva(aciertos: list[Acierto], motivo: str) -> str:
    """Reserva siempre correcta: los pasajes del reporte, sin redactar."""
    lineas = [f"No pude redactar una respuesta verificable ({motivo}). Estos son los pasajes del "
              "reporte más relevantes para su pregunta:"]
    for i, a in enumerate(aciertos[:3], start=1):
        extracto = a.texto if len(a.texto) <= 350 else a.texto[:350].rstrip() + "…"
        lineas.append(f"• [F{i}] {extracto}")
    return "\n".join(lineas)


def _punto(aciertos: list[Acierto], respuesta: str) -> list[dict[str, Any]]:
    """Coordenada para llevar el mapa a la imagen citada (se lee de los DATOS, no del texto)."""
    # Solo las imágenes que la respuesta CITA: volar a una imagen que el modelo
    # no usó llevaría el mapa a un sitio que no tiene que ver con la respuesta.
    for i in (int(n) for n in _REFERENCIA.findall(respuesta)):
        if 1 <= i <= len(aciertos):
            a = aciertos[i - 1]
            if a.tipo == "IMAGEN" and a.metadatos.get("lat") is not None:
                return [{"lat": a.metadatos["lat"], "lon": a.metadatos["lon"],
                         "image_index": a.image_index}]
    return []


class ConversarSobreReporte:
    def __init__(self, embeddings: Embeddings, indice: IndiceVectorial, redactor: Redactor,
                 conversaciones: Conversaciones, exigir_disponible: Callable[[int, int], dict],
                 k: int, distancia_maxima: float) -> None:
        self._embeddings = embeddings
        self._indice = indice
        self._redactor = redactor
        self._conversaciones = conversaciones
        self._exigir_disponible = exigir_disponible
        self._k = k
        self._distancia_maxima = distancia_maxima

    def preparar(self, proyecto_id: int, vuelo_id: int, pregunta: str,
                 sesion_id: int | None) -> tuple[int, str]:
        """Todo lo que puede fallar ANTES de abrir el flujo (404, 409): así el
        error llega con el contrato JSON habitual y no como evento SSE."""
        estado = self._exigir_disponible(proyecto_id, vuelo_id)
        sesion = self._conversaciones.asegurar_sesion(proyecto_id, vuelo_id, sesion_id)
        return sesion, estado["flightCode"]

    def conversar(self, vuelo_id: int, codigo_vuelo: str, pregunta: str, sesion_id: int
                  ) -> Iterator[tuple[str, dict[str, Any]]]:
        inicio = time.monotonic()
        pregunta = pregunta.strip()
        yield "session", {"sessionId": sesion_id, "flightCode": codigo_vuelo}

        historial = self._conversaciones.historial(sesion_id, 3)
        self._conversaciones.registrar(sesion_id, "user", pregunta)

        # Una pregunta de seguimiento corta («¿y la imagen 20?») se busca junto
        # con la anterior, que es la que lleva el tema.
        consulta = pregunta
        if historial and len(pregunta) < 60:
            consulta = f"{historial[-1][0]} {pregunta}"
        try:
            vector = self._embeddings.de_consulta(consulta)
        except ModeloNoDisponible as exc:
            log.warning("Sin embeddings para la pregunta: %s", exc)
            yield "error", {"message": "El modelo de búsqueda semántica no está disponible en este "
                                       "momento. Inténtelo de nuevo en unos instantes."}
            return

        aciertos = [a for a in self._indice.buscar(vuelo_id, vector, self._k)
                    if a.distancia <= self._distancia_maxima]
        fuentes = fuentes_dto(aciertos)
        yield "sources", {"sources": fuentes}

        if not aciertos:
            yield from self._cerrar(sesion_id, inicio, NO_ESTA, True, None, "SIN_CONTEXTO", [], [])
            return

        contexto = "\n\n".join(f"{_rotulo(i, a)}\n{a.texto}" for i, a in enumerate(aciertos, 1))
        previo = "".join(f"Usuario: {u}\nAsistente: {r}\n" for u, r in historial)
        usuario = (f"FRAGMENTOS DEL REPORTE DEL VUELO {codigo_vuelo}:\n\n{contexto}\n\n"
                   + (f"CONVERSACIÓN PREVIA:\n{previo}\n" if previo else "")
                   + f"PREGUNTA: {pregunta}")

        texto = ""
        try:
            for trozo in self._redactor.en_streaming(SISTEMA, usuario):
                texto += trozo
                yield "token", {"text": trozo}
        except ModeloNoDisponible as exc:
            log.warning("El modelo no respondió; se entrega la respuesta extractiva: %s", exc)
            respuesta = respuesta_extractiva(aciertos, "el modelo de lenguaje no está disponible")
            yield from self._cerrar(sesion_id, inicio, respuesta, False,
                                    "el modelo de lenguaje no está disponible", "SEMANTICO",
                                    fuentes, _punto(aciertos, ""))
            return

        texto = texto.strip()
        motivo = None
        if not texto:
            motivo = "el modelo respondió vacío"
        else:
            ajenas = intrusas(texto, cifras_permitidas(pregunta, aciertos))
            if ajenas:
                motivo = "el modelo escribió cifras que no están en el reporte: " + ", ".join(ajenas)
            elif contiene_vaguedad(texto):
                motivo = "el modelo presentó como aproximado un dato exacto"
        if motivo:
            log.info("Respuesta del modelo descartada: %s", motivo)
            yield from self._cerrar(sesion_id, inicio, respuesta_extractiva(aciertos, motivo),
                                    False, motivo, "SEMANTICO", fuentes, _punto(aciertos, ""))
            return
        yield from self._cerrar(sesion_id, inicio, texto, True, None, "SEMANTICO", fuentes,
                                _punto(aciertos, texto))

    def _cerrar(self, sesion_id: int, inicio: float, respuesta: str, verificada: bool,
                motivo: str | None, tipo: str, fuentes: list[dict[str, Any]],
                datos: list[dict[str, Any]]) -> Iterator[tuple[str, dict[str, Any]]]:
        latencia = int((time.monotonic() - inicio) * 1000)
        self._conversaciones.registrar(sesion_id, "assistant", respuesta, source_type=tipo,
                                       latency_ms=latencia, sources=fuentes)
        yield "result", {
            "answer": respuesta, "verified": verificada, "fallbackReason": motivo,
            "sourceType": tipo, "sources": fuentes, "data": datos, "latencyMs": latencia,
            # Campos del contrato anterior, que el frontend sigue entendiendo.
            "intent": None, "unit": None, "unreadable": False, "rowsConsidered": None,
            "rowsTotal": None, "notes": [],
        }
        yield "done", {"latencyMs": latencia}
