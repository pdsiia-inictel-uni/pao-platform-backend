"""Raíz de composición: el único lugar que sabe qué adaptador implementa cada puerto.

Los casos de uso no conocen FastAPI, psycopg ni httpx; aquí se les entregan
sus dependencias ya construidas. Es el equivalente de las clases *Config de
Spring del sistema Java.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache

from geoportal.compartido.domain.vo import NombreCapa, SlugCapa
from geoportal.compartido.infrastructure.config import MB, Ajustes, ajustes
from geoportal.compartido.infrastructure.db import conexion
from geoportal.compartido.infrastructure.ollama import Ollama
from geoportal.contextos.analisis.application.consultar_pixel import ConsultarPixel
from geoportal.contextos.analisis.domain.modelo import (
    ConversorUtm,
    EnsambladorMuestraPixel,
    PoliticaPixelSinDato,
)
from geoportal.contextos.analisis.infrastructure.adaptadores import CatalogoYCargas, GeoServerWms
from geoportal.contextos.cargas.application.cargar_ortofoto import CargarOrtofoto
from geoportal.contextos.cargas.domain.modelo import PoliticaDeCarga
from geoportal.contextos.cargas.domain.vo import LimitesDeCarga
from geoportal.contextos.cargas.infrastructure.almacen import AlmacenTemporalDeCargas
from geoportal.contextos.cargas.infrastructure.geotiff import InspectorGeoTiffEncabezado
from geoportal.contextos.cargas.infrastructure.kmz import (
    CompositorDeMosaico,
    ConversorKmzAWorldImage,
    LectorKmz,
)
from geoportal.contextos.cargas.infrastructure.repositorio import CargaSql
from geoportal.contextos.catalogo.application.casos_de_uso import ListarCapas, ObtenerCapa
from geoportal.contextos.catalogo.infrastructure.repositorio import CapaRasterSql
from geoportal.contextos.conocimiento.application.conversar import ConversarSobreReporte
from geoportal.contextos.conocimiento.application.indexar import IndexarReporte
from geoportal.contextos.conocimiento.infrastructure.adaptadores import (
    ConversacionesSql,
    EmbeddingsOllama,
    FuenteSql,
    IndiceSql,
    RedactorOllama,
)
from geoportal.contextos.geoservicios.infrastructure.geoserver import GeoServerRest, cliente_lectura
from geoportal.contextos.proyectos.application.casos_de_uso import (
    CrearProyecto,
    ExigirProyecto,
    ListarProyectos,
)
from geoportal.contextos.proyectos.infrastructure.repositorio import ProyectoSql
from geoportal.contextos.reportes.application.casos_de_uso import (
    CargarEnProyecto,
    ConsultasDeVuelos,
    ContextoDeVuelo,
    EliminarProyecto,
    GestionDeReportes,
)
from geoportal.contextos.reportes.application.resumen import ResumirProyecto
from geoportal.contextos.reportes.infrastructure.almacen import AlmacenDeReportesEnDisco
from geoportal.contextos.reportes.infrastructure.extraccion import ETIQUETAS, ExtractorPdf
from geoportal.contextos.reportes.infrastructure.redaccion import RedaccionOllama
from geoportal.contextos.reportes.infrastructure.vuelos import RastersSql, VuelosSql
from geoportal.contextos.territorio.infrastructure.geojson import DivisionPoliticaGeoJson

log = logging.getLogger(__name__)


def ahora() -> datetime:
    return datetime.now(timezone.utc)


class TareasEnHilos:
    """Trabajo en segundo plano (extracción + indexación) fuera del ciclo de la petición.

    Sin cola externa: el trabajo es corto, y si el proceso se reiniciara a mitad
    el PDF sigue en disco y basta con volver a confirmarlo. Dos hilos: el
    parseo es intensivo en CPU y el modelo de embeddings, en CPU, también.
    """

    def __init__(self, hilos: int = 2) -> None:
        self._ejecutor = ThreadPoolExecutor(max_workers=hilos, thread_name_prefix="segundo-plano")

    def lanzar(self, funcion, *argumentos) -> None:
        futuro = self._ejecutor.submit(funcion, *argumentos)
        futuro.add_done_callback(
            lambda f: f.exception() and log.error("Tarea en segundo plano fallida",
                                                  exc_info=f.exception()))

    def cerrar(self) -> None:
        self._ejecutor.shutdown(wait=False, cancel_futures=True)


@dataclass
class Servicios:
    ajustes: Ajustes
    listar_capas: ListarCapas
    obtener_capa: ObtenerCapa
    consultar_pixel: ConsultarPixel
    listar_proyectos: ListarProyectos
    crear_proyecto: CrearProyecto
    eliminar_proyecto: EliminarProyecto
    cargar_en_proyecto: CargarEnProyecto
    gestion_de_reportes: GestionDeReportes
    consultas_de_vuelos: ConsultasDeVuelos
    contexto_de_vuelo: ContextoDeVuelo
    resumir_proyecto: ResumirProyecto
    conversar: ConversarSobreReporte
    indexar: IndexarReporte
    extractor: ExtractorPdf
    almacen_de_reportes: AlmacenDeReportesEnDisco
    ollama: Ollama
    geoserver_lectura: object
    tareas: TareasEnHilos


def construir(cfg: Ajustes | None = None) -> Servicios:
    cfg = cfg or ajustes()

    # --- infraestructura compartida ------------------------------------------------
    geoserver_lectura = cliente_lectura(cfg.app_geoserver_url, cfg.app_geoserver_user,
                                        cfg.app_geoserver_password, cfg.app_geoserver_timeout_conexion,
                                        cfg.app_geoserver_timeout_lectura)
    publicador = GeoServerRest(cfg.app_geoserver_url, cfg.app_carga_geoserver_user,
                               cfg.app_carga_geoserver_password, cfg.app_geoserver_timeout_conexion,
                               cfg.app_carga_timeout_publicacion,
                               (cfg.app_geoserver_user, cfg.app_geoserver_password))
    ollama = Ollama(cfg.app_ollama_url, cfg.app_ollama_modelo, cfg.app_ollama_modelo_embeddings,
                    cfg.app_ollama_timeout_chat)
    tareas = TareasEnHilos()

    # --- repositorios -----------------------------------------------------------------
    capas = CapaRasterSql(conexion)
    cargas = CargaSql(conexion)
    proyectos = ProyectoSql(conexion)
    vuelos = VuelosSql(conexion)
    rasters = RastersSql(conexion)

    # --- cargas ----------------------------------------------------------------------
    # Las capas solo se guardan en GeoServer: aquí, una copia temporal por subida.
    almacen_cargas = AlmacenTemporalDeCargas()
    politica = PoliticaDeCarga(LimitesDeCarga(
        cfg.tamano_maximo_carga, cfg.app_carga_megapixeles_maximos, cfg.app_carga_bandas_minimas,
        cfg.app_carga_bandas_maximas, cfg.app_carga_max_por_origen))
    conversor = ConversorKmzAWorldImage(
        LectorKmz(cfg.app_carga_kmz_max_entradas, cfg.app_carga_kmz_tamano_descomprimido_mb * MB),
        CompositorDeMosaico(cfg.app_carga_kmz_megapixeles_mosaico))
    cargar_ortofoto = CargarOrtofoto(cargas, almacen_cargas, InspectorGeoTiffEncabezado(),
                                     conversor, publicador, politica, cfg.app_carga_workspace, ahora)

    def retirar_capa(slug: str, wms_layer: str) -> bool:
        # Si GeoServer falla, la excepción detiene el borrado del proyecto (503):
        # no se borra la fila de una capa que sigue publicada.
        publicador.despublicar(NombreCapa.desde_cualificado(wms_layer, cfg.app_carga_workspace))
        return cargas.eliminar(SlugCapa(slug))

    # --- proyectos y reportes ---------------------------------------------------------
    exigir_proyecto = ExigirProyecto(proyectos)
    contexto = ContextoDeVuelo(exigir_proyecto, vuelos)
    almacen_reportes = AlmacenDeReportesEnDisco(cfg.directorio_reportes)
    extractor = ExtractorPdf(conexion, almacen_reportes.relativa)

    # --- búsqueda semántica -----------------------------------------------------------
    indice = IndiceSql(conexion)
    embeddings = EmbeddingsOllama(ollama, cfg.app_rag_dimension)
    indexar = IndexarReporte(FuenteSql(conexion, ETIQUETAS, almacen_reportes.absoluta),
                             embeddings, indice)

    gestion = GestionDeReportes(exigir_proyecto, almacen_reportes, extractor, vuelos, tareas,
                                indexar, cfg.tamano_maximo_reporte, cfg.app_reportes_previa_minutos)
    consultas = ConsultasDeVuelos(exigir_proyecto, contexto, extractor, rasters)
    conversar = ConversarSobreReporte(embeddings, indice, RedactorOllama(ollama),
                                      ConversacionesSql(conexion),
                                      consultas.exigir_chat_disponible,
                                      cfg.app_rag_fragmentos_recuperados,
                                      cfg.app_rag_distancia_maxima)

    return Servicios(
        ajustes=cfg,
        listar_capas=ListarCapas(capas),
        obtener_capa=ObtenerCapa(capas),
        consultar_pixel=ConsultarPixel(
            CatalogoYCargas(capas, cargas),
            GeoServerWms(geoserver_lectura, cfg.app_geoserver_ventana_pixeles,
                         cfg.app_geoserver_gsd_defecto_cm),
            EnsambladorMuestraPixel(PoliticaPixelSinDato(), ConversorUtm()), ahora),
        listar_proyectos=ListarProyectos(proyectos),
        crear_proyecto=CrearProyecto(proyectos),
        eliminar_proyecto=EliminarProyecto(proyectos, rasters, retirar_capa, almacen_reportes),
        cargar_en_proyecto=CargarEnProyecto(exigir_proyecto, gestion, cargar_ortofoto, vuelos,
                                            rasters),
        gestion_de_reportes=gestion,
        consultas_de_vuelos=consultas,
        contexto_de_vuelo=contexto,
        resumir_proyecto=ResumirProyecto(exigir_proyecto, rasters, extractor,
                                         DivisionPoliticaGeoJson(), RedaccionOllama(ollama)),
        conversar=conversar,
        indexar=indexar,
        extractor=extractor,
        almacen_de_reportes=almacen_reportes,
        ollama=ollama,
        geoserver_lectura=geoserver_lectura,
        tareas=tareas,
    )


@lru_cache(maxsize=1)
def servicios() -> Servicios:
    return construir()
