"""API de reportes, vuelos, capas del proyecto y resumen."""

from __future__ import annotations

import logging
import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Path, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, Response

from geoportal.compartido.domain.vo import PATRON_SLUG
from geoportal.compartido.interfaces.respuestas import ip_cliente
from geoportal.contenedor import Servicios, servicios
from geoportal.contextos.cargas.domain.vo import TipoProducto
from geoportal.contextos.reportes.domain.modelo import PATRON_CODIGO_VUELO, ReporteRechazado
from geoportal.contextos.reportes.infrastructure.paginas import pagina_png

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/proyectos/{proyecto_id}", tags=["Reportes y vuelos"])

ProyectoId = Annotated[int, Path(ge=1)]
VueloId = Annotated[int, Path(ge=1)]
Pagina = Annotated[int, Path(ge=1, le=500)]


def _hay(archivo: UploadFile | None) -> bool:
    return archivo is not None and bool(archivo.filename) and (archivo.size or 0) > 0


def _png(ruta) -> FileResponse:
    return FileResponse(ruta, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


# ---------------------------------------------------------------------------
#  Vista previa del PDF → confirmación
# ---------------------------------------------------------------------------
@router.post("/reportes/previsualizacion", status_code=201, tags=["Vista previa del PDF"],
             summary="Sube un PDF a la zona de espera y devuelve su vista previa",
             description="No registra nada: lee el PDF y devuelve el vuelo que declara, sus cifras, "
                         "sus advertencias y el número de páginas para revisarlas antes de confirmar.")
def previsualizar(proyecto_id: ProyectoId, reporte: UploadFile = File(...),
                  s: Servicios = Depends(servicios)):
    if not _hay(reporte):
        raise ReporteRechazado("No se recibió ningún archivo.")
    previa = s.gestion_de_reportes.previsualizar(proyecto_id, reporte.file, reporte.filename)
    return JSONResponse(jsonable_encoder(previa), status_code=201)


@router.get("/reportes/previsualizacion/{token}", tags=["Vista previa del PDF"],
            summary="Vuelve a consultar una vista previa pendiente")
def consultar_previa(proyecto_id: ProyectoId, token: UUID, s: Servicios = Depends(servicios)):
    return jsonable_encoder(s.gestion_de_reportes.consultar_previa(proyecto_id, token))


@router.get("/reportes/previsualizacion/{token}/paginas/{numero}", tags=["Vista previa del PDF"],
            summary="Página de la vista previa renderizada como PNG", response_class=FileResponse)
def pagina_de_previa(proyecto_id: ProyectoId, token: UUID, numero: Pagina,
                     s: Servicios = Depends(servicios)):
    ruta = s.gestion_de_reportes.ruta_de_previa(proyecto_id, token)
    return _png(pagina_png(ruta, numero, ruta.parent))


@router.post("/reportes/previsualizacion/{token}/confirmar", status_code=201,
             tags=["Vista previa del PDF"], summary="Confirma el PDF revisado",
             description="Registra el vuelo si no existía, archiva el reporte anterior y lanza la "
                         "extracción y la indexación semántica. El chat se activa al terminar.")
def confirmar(proyecto_id: ProyectoId, token: UUID, s: Servicios = Depends(servicios)):
    return JSONResponse(jsonable_encoder(s.gestion_de_reportes.confirmar(proyecto_id, token)),
                        status_code=201)


@router.delete("/reportes/previsualizacion/{token}", status_code=204, tags=["Vista previa del PDF"],
               summary="Descarta la vista previa sin registrar nada")
def descartar(proyecto_id: ProyectoId, token: UUID, s: Servicios = Depends(servicios)):
    s.gestion_de_reportes.descartar(proyecto_id, token)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
#  Subida combinada (compatibilidad) y capas del proyecto
# ---------------------------------------------------------------------------
@router.post("/carga", status_code=201, summary="Sube el reporte PDF, la capa, o ambos",
             description="Multipart: `reporte` (PDF, opcional), `ortofoto` (GeoTIFF o KMZ, opcional) "
                         "y `tipo` (ORTOMOSAICO, INDICE_VEGETACION, MAPA_CALOR, IMAGEN_SATELITAL).")
def cargar(proyecto_id: ProyectoId, request: Request,
           reporte: UploadFile | None = File(default=None),
           ortofoto: UploadFile | None = File(default=None),
           tipo: str | None = Form(default=None), s: Servicios = Depends(servicios)):
    hay_reporte, hay_ortofoto = _hay(reporte), _hay(ortofoto)
    tipo_producto = TipoProducto.desde(tipo)
    resultado = s.cargar_en_proyecto.ejecutar(
        proyecto_id,
        (reporte.file, reporte.filename) if hay_reporte else None,
        (ortofoto.file, ortofoto.filename, ortofoto.size or 0) if hay_ortofoto else None,
        tipo_producto,
        ip_cliente(request.headers, request.client.host if request.client else None))
    log.info("Carga en proyecto %s: reporte=%s capa=%s vuelo=%s", proyecto_id, hay_reporte,
             hay_ortofoto, resultado["codigoVuelo"])
    return JSONResponse(jsonable_encoder(resultado), status_code=201)


@router.get("/ortofotos", summary="Capas del proyecto, con su tipo y su representación")
def ortofotos(proyecto_id: ProyectoId, s: Servicios = Depends(servicios)):
    return jsonable_encoder(s.consultas_de_vuelos.ortofotos(proyecto_id))


@router.get("/resumen", summary="Ubicación, capas, superficie y estado del chat")
def resumen(proyecto_id: ProyectoId, s: Servicios = Depends(servicios)):
    return jsonable_encoder(s.resumir_proyecto.ejecutar(proyecto_id))


@router.get("/resumen/narrativa", summary="El mismo resumen en prosa, verificado")
def narrativa(proyecto_id: ProyectoId, s: Servicios = Depends(servicios)):
    return s.resumir_proyecto.narrativa(proyecto_id)


# ---------------------------------------------------------------------------
#  Vuelos
# ---------------------------------------------------------------------------
@router.get("/vuelos", summary="Vuelos del proyecto y estado de su reporte y de su índice")
def vuelos(proyecto_id: ProyectoId, s: Servicios = Depends(servicios)):
    return jsonable_encoder(s.consultas_de_vuelos.vuelos(proyecto_id))


@router.post("/vuelos/{vuelo_id}/reporte", status_code=202,
             summary="Sube o reemplaza el PDF de un vuelo existente")
def subir_reporte(proyecto_id: ProyectoId, vuelo_id: VueloId,
                  codigoVuelo: str = Form(...), archivo: UploadFile = File(...),  # noqa: N803
                  s: Servicios = Depends(servicios)):
    if not re.match(PATRON_CODIGO_VUELO, codigoVuelo or ""):
        raise ReporteRechazado("El código de vuelo solo admite minúsculas, dígitos, punto, guion y "
                               "guion bajo.")
    if not _hay(archivo):
        raise ReporteRechazado("No se recibió ningún archivo.")
    vuelo = s.contexto_de_vuelo.exigir(proyecto_id, vuelo_id)
    resultado = s.gestion_de_reportes.subir_a_vuelo(proyecto_id, vuelo, codigoVuelo, archivo.file,
                                                    archivo.filename)
    return JSONResponse(jsonable_encoder(resultado), status_code=202)


@router.get("/vuelos/{vuelo_id}/reporte/estado",
            summary="Estado del reporte, de su indexación y disponibilidad del chat")
def estado(proyecto_id: ProyectoId, vuelo_id: VueloId, s: Servicios = Depends(servicios)):
    return jsonable_encoder(s.consultas_de_vuelos.estado(proyecto_id, vuelo_id))


@router.get("/vuelos/{vuelo_id}/reporte/paginas/{numero}", response_class=FileResponse,
            summary="Página del reporte confirmado, renderizada como PNG (para las citas del chat)")
def pagina_de_reporte(proyecto_id: ProyectoId, vuelo_id: VueloId, numero: Pagina,
                      s: Servicios = Depends(servicios)):
    from pathlib import Path as Ruta
    from geoportal.contextos.reportes.domain.modelo import VueloNoEncontrado

    vuelo = s.contexto_de_vuelo.exigir(proyecto_id, vuelo_id)
    reporte = s.extractor.reporte_listo(vuelo.id)
    if reporte is None:
        raise VueloNoEncontrado(f"El vuelo «{vuelo.codigo}» no tiene un reporte procesado.")
    ruta = Ruta(reporte["file_path"])
    return _png(pagina_png(ruta, numero, ruta.parent))


@router.get("/vuelos/{vuelo_id}/resultados-imagen.geojson", summary="Resultados por imagen")
def resultados(proyecto_id: ProyectoId, vuelo_id: VueloId, s: Servicios = Depends(servicios)):
    return JSONResponse(s.consultas_de_vuelos.geojson(proyecto_id, vuelo_id),
                        media_type="application/geo+json")


@router.get("/vuelos/{vuelo_id}/resumen", summary="Cifras del resumen y archivos declarados")
def resumen_de_vuelo(proyecto_id: ProyectoId, vuelo_id: VueloId, s: Servicios = Depends(servicios)):
    return jsonable_encoder(s.consultas_de_vuelos.resumen(proyecto_id, vuelo_id))


@router.get("/vuelos/{vuelo_id}/validacion", summary="Coherencia entre reporte y ortofoto")
def validacion(proyecto_id: ProyectoId, vuelo_id: VueloId, s: Servicios = Depends(servicios)):
    return s.consultas_de_vuelos.validacion(proyecto_id, vuelo_id)


@router.put("/vuelos/{vuelo_id}/ortofotos/{slug}", status_code=204,
            summary="Vincula una capa del proyecto al vuelo")
def asociar(proyecto_id: ProyectoId, vuelo_id: VueloId,
            slug: Annotated[str, Path(pattern=PATRON_SLUG)], s: Servicios = Depends(servicios)):
    s.consultas_de_vuelos.asociar_ortofoto(proyecto_id, vuelo_id, slug)
    return Response(status_code=204)
