"""API de proyectos."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from geoportal.contenedor import Servicios, servicios
from geoportal.contextos.proyectos.application.casos_de_uso import proyecto_dto

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/proyectos", tags=["Proyectos"])

ProyectoId = Annotated[int, Path(ge=1)]


class CrearProyectoPeticion(BaseModel):
    """Los límites (120 / 2000) los valida el dominio, con mensajes en español."""

    nombre: str | None = Field(default=None, description="Hasta 120 caracteres")
    descripcion: str | None = Field(default=None, description="Opcional, hasta 2000 caracteres")


@router.get("", summary="Lista los proyectos con sus vuelos, reportes y capas")
def listar(s: Servicios = Depends(servicios)):
    return s.listar_proyectos.ejecutar()


@router.post("", status_code=201, summary="Crea un proyecto",
             description="El identificador de URL se deriva del nombre; si ya existe, se numera.")
def crear(peticion: CrearProyectoPeticion, s: Servicios = Depends(servicios)):
    proyecto = s.crear_proyecto.ejecutar(peticion.nombre, peticion.descripcion)
    log.info("Proyecto %s creado: «%s»", proyecto.id, proyecto.nombre)
    return JSONResponse(jsonable_encoder(proyecto_dto(proyecto)), status_code=201,
                        headers={"Location": f"/api/v1/proyectos/{proyecto.id}"})


@router.delete("/{proyecto_id}", summary="Elimina un proyecto y su contenido",
               description="Retira sus capas de GeoServer y del disco, y borra vuelos, reportes, "
                           "datos extraídos y fragmentos. Los PDF quedan archivados.")
def eliminar(proyecto_id: ProyectoId, s: Servicios = Depends(servicios)):
    return s.eliminar_proyecto.ejecutar(proyecto_id)
