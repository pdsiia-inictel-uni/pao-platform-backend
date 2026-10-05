"""Casos de uso del catálogo y su representación pública."""

from __future__ import annotations

from typing import Any

from geoportal.compartido.domain.excepciones import CapaNoEncontrada
from geoportal.compartido.domain.vo import Extension, SlugCapa
from geoportal.contextos.catalogo.domain.modelo import CapaRaster, CapaRasterRepositorio


def extension_dto(extension: Extension) -> dict[str, float]:
    return {"minLon": extension.min_x, "minLat": extension.min_y,
            "maxLon": extension.max_x, "maxLat": extension.max_y}


def resumen_dto(capa: CapaRaster) -> dict[str, Any]:
    return {
        "slug": capa.slug.valor,
        "titulo": capa.titulo,
        "wmsLayer": capa.nombre_capa.cualificado,
        "sridNativo": capa.srid_nativo.codigo_epsg,
        "extension": extension_dto(capa.extension),
        "gsdCm": capa.gsd_cm,
        "fechaCaptura": capa.fecha_captura,
    }


def detalle_dto(capa: CapaRaster) -> dict[str, Any]:
    return {
        **resumen_dto(capa),
        "descripcion": capa.descripcion,
        "sensor": capa.sensor,
        "bandas": list(capa.bandas),
        "parcelas": [{"codigo": p.codigo, "nombre": p.nombre, "superficieHa": p.superficie.valor}
                     for p in capa.parcelas],
        "superficieTotalHa": capa.superficie_total.valor,
    }


class ListarCapas:
    def __init__(self, repositorio: CapaRasterRepositorio) -> None:
        self._repositorio = repositorio

    def ejecutar(self) -> list[dict[str, Any]]:
        return [resumen_dto(c) for c in self._repositorio.listar_publicadas()]


class ObtenerCapa:
    def __init__(self, repositorio: CapaRasterRepositorio) -> None:
        self._repositorio = repositorio

    def ejecutar(self, slug_solicitado: str) -> dict[str, Any]:
        slug = SlugCapa(slug_solicitado)
        capa = self._repositorio.buscar_publicada_por_slug(slug)
        if capa is None:
            raise CapaNoEncontrada(slug.valor)
        capa.exigir_consultable()
        return detalle_dto(capa)
