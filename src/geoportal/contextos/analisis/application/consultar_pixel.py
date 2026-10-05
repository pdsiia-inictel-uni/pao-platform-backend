"""Caso de uso: valores de banda en un punto de una capa."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from geoportal.compartido.domain.excepciones import CapaNoEncontrada
from geoportal.compartido.domain.vo import Coordenada, SlugCapa
from geoportal.contextos.analisis.domain.modelo import (
    EnsambladorMuestraPixel,
    MuestraPixel,
    ValorBanda,
)
from geoportal.contextos.catalogo.domain.modelo import CapaRaster


class CapasConsultables(Protocol):
    """Resuelve un slug contra el catálogo curado O contra las cargas."""

    def buscar_consultable_por_slug(self, slug: SlugCapa) -> CapaRaster | None: ...


class ConsultaPixel(Protocol):
    def consultar(self, capa: CapaRaster, punto: Coordenada) -> list[ValorBanda]: ...


def muestra_dto(m: MuestraPixel) -> dict[str, Any]:
    return {
        "slug": m.capa.valor,
        "coordenada": {
            "wgs84": {"lon": m.coordenada.longitud, "lat": m.coordenada.latitud},
            "utm": None if m.utm is None else {
                "zona": m.utm.designacion, "este": m.utm.este, "norte": m.utm.norte,
                "epsg": m.utm.src.codigo_epsg},
        },
        "sinDato": m.sin_dato,
        "bandas": [{"nombre": b.nombre, "valor": b.valor} for b in m.bandas],
        "color": None if m.color is None else {"hex": m.color.hex, "rgb": m.color.rgb},
        "consultadoEn": m.consultado_en,
    }


class ConsultarPixel:
    def __init__(self, capas: CapasConsultables, consulta: ConsultaPixel,
                 ensamblador: EnsambladorMuestraPixel, reloj: Callable[[], datetime]) -> None:
        self._capas = capas
        self._consulta = consulta
        self._ensamblador = ensamblador
        self._reloj = reloj

    def ejecutar(self, slug: str, lon: float, lat: float) -> dict[str, Any]:
        identidad = SlugCapa(slug)
        punto = Coordenada.wgs84(lon, lat)
        ahora = self._reloj()
        capa = self._capas.buscar_consultable_por_slug(identidad)
        if capa is None:
            raise CapaNoEncontrada(identidad.valor)
        capa.exigir_consultable()
        # Un punto fuera de la extensión no molesta al servidor de mapas: el
        # dominio ya sabe que ahí no hay información.
        bandas = self._consulta.consultar(capa, punto) if capa.contiene(punto) else []
        return muestra_dto(self._ensamblador.ensamblar(capa, punto, bandas, ahora))
