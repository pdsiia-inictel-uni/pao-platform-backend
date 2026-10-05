"""GetFeatureInfo contra GeoServer y resolución de capas consultables."""

from __future__ import annotations

import json
import logging
import math

import httpx

from geoportal.compartido.application.excepciones import ServidorMapasNoDisponible
from geoportal.compartido.domain.excepciones import DatoDeDominioInvalido
from geoportal.compartido.domain.vo import Coordenada, Extension, SlugCapa
from geoportal.contextos.analisis.domain.modelo import ValorBanda
from geoportal.contextos.cargas.domain.modelo import PREFIJO, CargaRepositorio
from geoportal.contextos.catalogo.domain.modelo import CapaRaster, CapaRasterRepositorio

log = logging.getLogger(__name__)

_METROS_POR_GRADO = 111_320.0


def extraer_bandas(cuerpo: str | None) -> list[ValorBanda]:
    """Primera feature de la respuesta JSON; solo propiedades numéricas finitas."""
    if not cuerpo or not cuerpo.strip():
        return []
    try:
        raiz = json.loads(cuerpo)
    except json.JSONDecodeError as exc:
        raise ServidorMapasNoDisponible(
            "El servidor de mapas devolvió una respuesta que no es JSON válido") from exc
    features = raiz.get("features") if isinstance(raiz, dict) else None
    if not isinstance(features, list) or not features:
        return []
    propiedades = features[0].get("properties") if isinstance(features[0], dict) else None
    if not isinstance(propiedades, dict):
        return []
    bandas: list[ValorBanda] = []
    for nombre, valor in propiedades.items():
        if isinstance(valor, bool) or not isinstance(valor, (int, float)):
            continue
        if not math.isfinite(valor):
            continue
        try:
            bandas.append(ValorBanda(nombre, float(valor)))
        except DatoDeDominioInvalido as exc:
            raise ServidorMapasNoDisponible(
                f"La banda '{nombre}' devolvió un valor que no se puede interpretar") from exc
    return bandas


class GeoServerWms:
    """Implementa `ConsultaPixel` con un GetFeatureInfo sobre una ventana pequeña.

    La ventana se dimensiona con la resolución de la capa para que el píxel
    central del mapa caiga sobre el píxel del ráster que el usuario pulsó.
    """

    def __init__(self, cliente: httpx.Client, ventana_pixeles: int, gsd_defecto_cm: float) -> None:
        self._cliente = cliente
        self._ventana = ventana_pixeles
        self._gsd_defecto = gsd_defecto_cm

    def consultar(self, capa: CapaRaster, punto: Coordenada) -> list[ValorBanda]:
        centro = self._ventana // 2
        gsd = float(capa.gsd_cm) if capa.gsd_cm is not None else self._gsd_defecto
        semilado = (gsd / 100.0) * centro / _METROS_POR_GRADO
        bbox = Extension.ventana_centrada_en(punto, semilado)
        parametros = {
            "SERVICE": "WMS", "VERSION": "1.1.1", "REQUEST": "GetFeatureInfo",
            "LAYERS": capa.nombre_capa.cualificado, "QUERY_LAYERS": capa.nombre_capa.cualificado,
            "SRS": bbox.src.codigo, "BBOX": bbox.como_bbox_ogc(),
            "WIDTH": self._ventana, "HEIGHT": self._ventana, "X": centro, "Y": centro,
            "INFO_FORMAT": "application/json", "FEATURE_COUNT": 1,
        }
        try:
            respuesta = self._cliente.get("/wms", params=parametros,
                                          headers={"Accept": "application/json"})
            respuesta.raise_for_status()
        except httpx.HTTPError as exc:
            log.error("Fallo consultando GetFeatureInfo de la capa %s: %s", capa.slug.valor, exc)
            raise ServidorMapasNoDisponible(
                "El servidor de mapas no respondió a la consulta de píxel") from exc
        return extraer_bandas(respuesta.text)


class CatalogoYCargas:
    """Implementa `CapasConsultables`. El prefijo `carga-` está reservado por un
    CHECK en la base de datos, así que los dos espacios de nombres no colisionan."""

    def __init__(self, catalogo: CapaRasterRepositorio, cargas: CargaRepositorio) -> None:
        self._catalogo = catalogo
        self._cargas = cargas

    def buscar_consultable_por_slug(self, slug: SlugCapa) -> CapaRaster | None:
        if slug.valor.startswith(PREFIJO):
            carga = self._cargas.buscar_por_slug(slug)
            return carga.como_capa_consultable() if carga else None
        return self._catalogo.buscar_publicada_por_slug(slug)
