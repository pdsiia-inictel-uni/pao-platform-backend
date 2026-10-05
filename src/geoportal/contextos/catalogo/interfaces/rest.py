"""API del catálogo curado y de la consulta de píxel."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder

from geoportal.compartido.domain.vo import PATRON_SLUG
from geoportal.contenedor import Servicios, servicios

router = APIRouter(prefix="/api/v1/capas", tags=["Capas ráster"])

Slug = Annotated[str, Path(pattern=PATRON_SLUG,
                           description="Identificador público: minúsculas, dígitos y guiones")]
_CACHE = {"Cache-Control": "max-age=300, public"}


@router.get("", summary="Lista las capas ráster publicadas")
def listar(s: Servicios = Depends(servicios)):
    return JSONResponse(jsonable_encoder(s.listar_capas.ejecutar()), headers=_CACHE)


@router.get("/{slug}", summary="Ficha detallada de una capa ráster")
def detalle(slug: Slug, s: Servicios = Depends(servicios)):
    return JSONResponse(jsonable_encoder(s.obtener_capa.ejecutar(slug)), headers=_CACHE)


@router.get("/{slug}/pixel", summary="Valores de banda en un punto",
            description="Acepta capas del catálogo y capas subidas a un proyecto (`carga-…`).")
def pixel(slug: Slug,
          lon: Annotated[float, Query(ge=-180, le=180, description="Longitud WGS84")],
          lat: Annotated[float, Query(ge=-90, le=90, description="Latitud WGS84")],
          s: Servicios = Depends(servicios)):
    return JSONResponse(jsonable_encoder(s.consultar_pixel.ejecutar(slug, lon, lat)),
                        headers={"Cache-Control": "no-store"})
