"""Resumen de un proyecto: dónde está, qué capas tiene, qué cubren y si hay chat.

Responde «¿qué es esto?» también en un proyecto SIN reporte: sin datos
extraídos no hay nada sobre lo que conversar, pero las capas sí dicen dónde se
voló. La ficha sale de la base de datos al instante; la prosa la redacta el
modelo aparte, se verifica y, si no supera la verificación, se entrega la
redacción determinista del sistema.
"""

from __future__ import annotations

import logging
import re
import threading
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from geoportal.compartido.application.excepciones import ServicioNoDisponible
from geoportal.compartido.domain.cifras import formato_es as cifra
from geoportal.compartido.domain.vo import Extension
from geoportal.contextos.cargas.domain.vo import TipoProducto
from geoportal.contextos.proyectos.application.casos_de_uso import ExigirProyecto
from geoportal.contextos.reportes.application.puertos import (
    ExtractorDeReportes,
    OrtofotoDelProyecto,
    RastersDelProyecto,
    RedaccionDeResumen,
)
from geoportal.contextos.territorio.domain.ubicacion import DivisionPolitica

log = logging.getLogger(__name__)

_MAXIMO_EN_CACHE = 200
_ESPERA_DEL_MODELO = 30.0
_LADO_MINIMO = 1e-5
_LONGITUD_MINIMA_DE_LUGAR = 4
_DISTRITO = re.compile(r"\bdistritos?\b")


def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto)
                   if unicodedata.category(c) != "Mn").lower()


@dataclass(frozen=True)
class _Zona:
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
    centro_lon: float
    centro_lat: float
    origen: str

    def como_extension(self) -> Extension:
        mx = max(self.max_lon - self.min_lon, _LADO_MINIMO) / 2
        my = max(self.max_lat - self.min_lat, _LADO_MINIMO) / 2
        cx, cy = (self.min_lon + self.max_lon) / 2, (self.min_lat + self.max_lat) / 2
        return Extension.en_wgs84(cx - mx, cy - my, cx + mx, cy + my)


def _desglose(por_tipo: list[dict[str, Any]]) -> str:
    partes = [f"{t['cantidad']} {TipoProducto[t['tipo']].nombre_para(t['cantidad'])}"
              for t in por_tipo]
    return partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " y " + partes[-1]


def _estado_del_chat(vuelos: list[dict[str, Any]] | None) -> dict[str, Any]:
    if vuelos is None:
        return {"estado": "NO_DISPONIBLE", "disponible": False,
                "mensaje": "No se pudo consultar el estado de sus reportes, así que el chat no está "
                           "disponible en este momento."}
    listos = sum(1 for v in vuelos if v.get("chatDisponible"))
    en_proceso = sum(1 for v in vuelos if v.get("reportStatus") in ("PENDING", "PROCESSING")
                     or (v.get("reportStatus") == "READY"
                         and v.get("indexStatus") in (None, "PENDING", "INDEXING")))
    fallidos = sum(1 for v in vuelos if v.get("reportStatus") == "FAILED"
                   or v.get("indexStatus") == "FAILED")
    if listos > 0:
        return {"estado": "DISPONIBLE", "disponible": True,
                "mensaje": "Tiene un vuelo con reporte procesado, así que el chat está disponible "
                           "para consultar su PDF." if listos == 1 else
                           f"Tiene {listos} vuelos con reporte procesado; el chat está disponible "
                           "para consultar sus PDF."}
    if en_proceso > 0:
        return {"estado": "PROCESANDO", "disponible": False,
                "mensaje": "Su reporte se está procesando: el chat se activará en cuanto termine."}
    if fallidos > 0:
        return {"estado": "ERROR", "disponible": False,
                "mensaje": "Su reporte no se pudo procesar, así que el chat no está disponible. "
                           "Suba de nuevo el PDF del reporte de resultados."}
    return {"estado": "SIN_REPORTE", "disponible": False,
            "mensaje": "Todavía no tiene un reporte de resultados, así que no hay chat: se activa "
                       "al subir, revisar y confirmar el reporte PDF de un vuelo."}


class ResumirProyecto:
    def __init__(self, proyectos: ExigirProyecto, rasters: RastersDelProyecto,
                 extractor: ExtractorDeReportes, division: DivisionPolitica,
                 redaccion: RedaccionDeResumen) -> None:
        self._proyectos = proyectos
        self._rasters = rasters
        self._extractor = extractor
        self._division = division
        self._redaccion = redaccion
        self._narrativas: dict[str, dict[str, Any]] = {}
        # Un solo resumen a la vez en el modelo: en CPU, dos redacciones
        # simultáneas tardan lo mismo que dos seguidas, pero bloquean el chat.
        self._modelo = threading.Semaphore(1)

    def ejecutar(self, proyecto_id: int) -> dict[str, Any]:
        proyecto = self._proyectos.ejecutar(proyecto_id)
        capas = self._rasters.ortofotos_del_proyecto(proyecto_id)
        envolvente = self._rasters.envolvente_del_proyecto(proyecto_id)
        try:
            vuelos = self._extractor.vuelos(proyecto_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("No se pudieron consultar los vuelos del proyecto %s: %s", proyecto_id, exc)
            vuelos = None

        zona = None
        if envolvente is not None:
            e = envolvente
            zona = _Zona(e.min_lon, e.min_lat, e.max_lon, e.max_lat, e.centro_lon, e.centro_lat,
                         "CAPAS")
        elif vuelos:
            for v in vuelos:
                if v.get("reportStatus") == "READY":
                    r = self._extractor.recuadro(v["flightId"])
                    if r:
                        zona = _Zona(r["minLon"], r["minLat"], r["maxLon"], r["maxLat"],
                                     (r["minLon"] + r["maxLon"]) / 2,
                                     (r["minLat"] + r["maxLat"]) / 2, "REPORTE")
                        break

        ubicacion = None
        if zona is not None:
            u = self._division.ubicar(zona.como_extension())
            ubicacion = {"departamentos": u.departamentos, "provincias": u.provincias,
                         "descripcion": u.describir(), "centroLon": zona.centro_lon,
                         "centroLat": zona.centro_lat, "origen": zona.origen,
                         "fuente": self._division.fuente()}

        por_tipo = self._contar_por_tipo(capas)
        superficie = (Decimal(repr(envolvente.superficie_ha)).quantize(Decimal("0.01"),
                                                                       rounding=ROUND_HALF_UP)
                      if envolvente else None)
        resoluciones = [c.gsd_cm for c in capas if c.gsd_cm is not None]
        resolucion = min(resoluciones) if resoluciones else None
        estados = [v.get("reportStatus") for v in (vuelos or [])]
        chat = _estado_del_chat(vuelos)
        texto = self._redactar(proyecto.nombre, len(capas), por_tipo, ubicacion, zona,
                               superficie, resolucion, chat)
        return {
            "proyectoId": proyecto_id, "nombre": proyecto.nombre, "ubicacion": ubicacion,
            "extension": None if zona is None else {"minLon": zona.min_lon, "minLat": zona.min_lat,
                                                    "maxLon": zona.max_lon, "maxLat": zona.max_lat},
            "superficieHa": superficie, "capas": len(capas), "capasPorTipo": por_tipo,
            "resolucionCm": resolucion, "vuelos": len(vuelos or []),
            "reportesListos": estados.count("READY"),
            "reportesEnProceso": estados.count("PENDING") + estados.count("PROCESSING"),
            "reportesFallidos": estados.count("FAILED"),
            "chat": chat, "texto": texto,
        }

    @staticmethod
    def _contar_por_tipo(capas: list[OrtofotoDelProyecto]) -> list[dict[str, Any]]:
        resultado = []
        for tipo in TipoProducto:
            cuantas = sum(1 for c in capas if TipoProducto.desde(c.tipo_producto) is tipo)
            if cuantas:
                resultado.append({"tipo": tipo.name, "etiqueta": tipo.etiqueta, "cantidad": cuantas})
        return resultado

    @staticmethod
    def _redactar(nombre, capas, por_tipo, ubicacion, zona, superficie, resolucion, chat) -> str:
        situado = bool(ubicacion and ubicacion["descripcion"])
        texto = f"«{nombre}»"
        if capas == 0:
            texto += " todavía no tiene capas publicadas"
            if situado:
                texto += f"; su reporte sitúa el vuelo en {ubicacion['descripcion']}"
            texto += "."
        else:
            texto += f" reúne {capas} {'capa' if capas == 1 else 'capas'} ({_desglose(por_tipo)})"
            if situado:
                texto += f" sobre {ubicacion['descripcion']}"
            elif zona is not None:
                texto += ", fuera de los límites del Perú"
            texto += "."
            if superficie is not None:
                texto += (" En conjunto cubren menos de 0,01 ha" if superficie < Decimal("0.01")
                          else f" En conjunto cubren {cifra(superficie)} ha")
                if resolucion is not None:
                    texto += f" y la resolución más fina es de {cifra(resolucion)} cm/píxel"
                texto += "."
        return texto + " " + chat["mensaje"]

    # --- narrativa -------------------------------------------------------------
    def narrativa(self, proyecto_id: int) -> dict[str, Any]:
        resumen = self.ejecutar(proyecto_id)
        clave = resumen["texto"]
        if clave in self._narrativas:
            return self._narrativas[clave]
        if not self._modelo.acquire(timeout=_ESPERA_DEL_MODELO):
            return self._del_sistema(resumen, "el modelo está redactando otro resumen")
        try:
            if clave in self._narrativas:
                return self._narrativas[clave]
            redactada = self._redaccion.redactar(self._hechos(resumen), clave)
            if not redactada.del_modelo or not redactada.verificada:
                return self._del_sistema(resumen, redactada.motivo)
            ajeno = self.lugar_ajeno(redactada.texto, resumen)
            if ajeno:
                log.info("La narrativa del proyecto %s nombra «%s», que no está en sus datos",
                         proyecto_id, ajeno)
                return self._del_sistema(resumen, "el modelo nombró un lugar que no está en los datos")
            narrativa = {"texto": redactada.texto, "autor": "MODELO", "verificada": True,
                         "motivo": None}
            if len(self._narrativas) >= _MAXIMO_EN_CACHE:
                self._narrativas.clear()
            self._narrativas[clave] = narrativa
            return narrativa
        except ServicioNoDisponible as exc:
            log.warning("No se pudo redactar la narrativa del proyecto %s: %s", proyecto_id, exc)
            return self._del_sistema(resumen, "el servicio de redacción no responde")
        finally:
            self._modelo.release()

    @staticmethod
    def _del_sistema(resumen: dict[str, Any], motivo: str | None) -> dict[str, Any]:
        return {"texto": resumen["texto"], "autor": "SISTEMA", "verificada": True, "motivo": motivo}

    @staticmethod
    def _hechos(r: dict[str, Any]) -> dict[str, Any]:
        u = r["ubicacion"]
        return {
            "proyecto": r["nombre"],
            "capas": r["capas"],
            "tipos_de_capa": _desglose(r["capasPorTipo"]) if r["capasPorTipo"] else "ninguna",
            "ubicacion": u["descripcion"] if u and u["descripcion"] else "no determinada",
            "superficie_ha": cifra(r["superficieHa"]) if r["superficieHa"] is not None else "no aplica",
            "resolucion_mas_fina_cm_por_pixel": (cifra(r["resolucionCm"])
                                                 if r["resolucionCm"] is not None else "no aplica"),
            "vuelos_con_reporte_procesado": r["reportesListos"],
            "chat": "disponible" if r["chat"]["disponible"] else "no disponible",
            "estado_del_chat": r["chat"]["mensaje"],
        }

    def lugar_ajeno(self, texto: str, resumen: dict[str, Any]) -> str | None:
        """Un lugar del Perú nombrado por el modelo que NO está en los datos."""
        normal = _sin_tildes(texto)
        nombre_proyecto = _sin_tildes(resumen["nombre"])
        permitidos: set[str] = set()
        if resumen["ubicacion"]:
            permitidos |= {_sin_tildes(n) for n in resumen["ubicacion"]["departamentos"]}
            permitidos |= {_sin_tildes(n) for n in resumen["ubicacion"]["provincias"]}
        for lugar in self._division.nombres_conocidos():
            candidato = _sin_tildes(lugar)
            if (len(candidato) < _LONGITUD_MINIMA_DE_LUGAR or candidato in permitidos
                    or candidato in nombre_proyecto):
                continue
            if re.search(r"(?<![^\W\d_])" + re.escape(candidato) + r"(?![^\W\d_])", normal):
                return lugar
        return "distrito" if _DISTRITO.search(normal) else None
