"""Composition root: the only place that knows which adapter implements each port.

Application services know nothing about FastAPI, psycopg or httpx; here they
receive their dependencies already built.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache

import httpx

from geoportal.analysis.application.query_services import PixelQueryService
from geoportal.analysis.domain.services import (
    NoDataPixelPolicy,
    PixelSampleAssembler,
    UtmConverter,
)
from geoportal.analysis.infrastructure.acl.queryable_layers import CatalogAndUploads
from geoportal.analysis.infrastructure.geoserver.feature_info import GeoServerFeatureInfo
from geoportal.catalog.application.query_services import RasterLayerQueryService
from geoportal.catalog.infrastructure.persistence.repositories import SqlRasterLayerRepository
from geoportal.geoservices.infrastructure.geoserver.rest_client import (
    GeoServerRestPublisher,
    read_client,
)
from geoportal.knowledge.application.command_services import (
    REPORT_LANGUAGE,
    ReportChatService,
    ReportIndexer,
)
from geoportal.knowledge.infrastructure.llm.ollama_adapters import (
    OllamaAnswerWriter,
    OllamaEmbeddings,
)
from geoportal.knowledge.infrastructure.persistence.conversations import SqlConversations
from geoportal.knowledge.infrastructure.persistence.report_source import SqlReportSource
from geoportal.knowledge.infrastructure.persistence.vector_index import PgVectorIndex
from geoportal.projects.application.command_services import ProjectCommandService
from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.projects.infrastructure.persistence.repositories import SqlProjectRepository
from geoportal.reports.application.command_services import (
    DeleteProjectCommandService,
    ProjectUploadCommandService,
    ReportCommandService,
)
from geoportal.reports.application.query_services import (
    FlightContext,
    FlightQueryService,
    ProjectSummaryQueryService,
)
from geoportal.reports.infrastructure.llm.summary_writer import OllamaSummaryWriter
from geoportal.reports.infrastructure.persistence.extraction import PdfReportExtractor
from geoportal.reports.infrastructure.persistence.flights import (
    SqlProjectFlights,
    SqlProjectRasters,
)
from geoportal.reports.infrastructure.storage.disk_report_storage import DiskReportStorage
from geoportal.shared.domain.value_objects import LayerName, LayerSlug
from geoportal.shared.infrastructure.configuration import MB, Settings, settings
from geoportal.shared.infrastructure.database import connection
from geoportal.shared.infrastructure.i18n import RequestTranslator
from geoportal.shared.infrastructure.ollama import Ollama
from geoportal.territory.infrastructure.geojson.political_division import (
    GeoJsonPoliticalDivision,
)
from geoportal.uploads.application.command_services import UploadLayerCommandService
from geoportal.uploads.domain.model.value_objects import UploadLimits
from geoportal.uploads.domain.services import UploadPolicy
from geoportal.uploads.infrastructure.geotiff.header_inspector import GeoTiffHeaderInspector
from geoportal.uploads.infrastructure.kmz.conversion import (
    KmzReader,
    KmzToWorldImageConverter,
    MosaicComposer,
)
from geoportal.uploads.infrastructure.persistence.repositories import SqlUploadRepository
from geoportal.uploads.infrastructure.storage.temporary_storage import TemporaryUploadStorage

log = logging.getLogger(__name__)


def now() -> datetime:
    return datetime.now(timezone.utc)


class ThreadedBackgroundTasks:
    """Background work (extraction + indexing) outside the request cycle.

    No external queue: the work is short, and if the process restarted half way
    the PDF is still on disk and confirming it again is enough. Two threads: the
    parsing is CPU intensive and so is the embedding model, on CPU.
    """

    def __init__(self, threads: int = 2) -> None:
        self._executor = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="background")

    def submit(self, function, *arguments) -> None:
        future = self._executor.submit(function, *arguments)
        future.add_done_callback(
            lambda f: f.exception() and log.error("Background task failed",
                                                  exc_info=f.exception()))

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


@dataclass
class Services:
    settings: Settings
    raster_layers: RasterLayerQueryService
    pixels: PixelQueryService
    project_queries: ProjectQueryService
    project_commands: ProjectCommandService
    delete_project: DeleteProjectCommandService
    project_uploads: ProjectUploadCommandService
    reports: ReportCommandService
    flights: FlightQueryService
    flight_context: FlightContext
    project_summary: ProjectSummaryQueryService
    chat: ReportChatService
    indexer: ReportIndexer
    extractor: PdfReportExtractor
    report_storage: DiskReportStorage
    ollama: Ollama
    geoserver_reader: httpx.Client
    tasks: ThreadedBackgroundTasks


def build(cfg: Settings | None = None) -> Services:
    cfg = cfg or settings()
    t = RequestTranslator()

    # --- shared infrastructure ------------------------------------------------------
    geoserver_reader = read_client(cfg.app_geoserver_url, cfg.app_geoserver_user,
                                   cfg.app_geoserver_password, cfg.app_geoserver_connect_timeout,
                                   cfg.app_geoserver_read_timeout)
    publisher = GeoServerRestPublisher(cfg.app_geoserver_url, cfg.app_upload_geoserver_user,
                                       cfg.app_upload_geoserver_password,
                                       cfg.app_geoserver_connect_timeout,
                                       cfg.app_upload_publish_timeout,
                                       (cfg.app_geoserver_user, cfg.app_geoserver_password))
    ollama = Ollama(cfg.app_ollama_url, cfg.app_ollama_model, cfg.app_ollama_embedding_model,
                    cfg.app_ollama_chat_timeout)
    tasks = ThreadedBackgroundTasks()

    # --- repositories -----------------------------------------------------------------
    raster_layers = SqlRasterLayerRepository(connection)
    uploads = SqlUploadRepository(connection)
    projects = SqlProjectRepository(connection)
    flights = SqlProjectFlights(connection)
    rasters = SqlProjectRasters(connection)

    # --- uploads ------------------------------------------------------------------------
    # Layers are only kept in GeoServer: here, one temporary copy per upload.
    policy = UploadPolicy(UploadLimits(
        cfg.max_upload_size, cfg.app_upload_max_megapixels, cfg.app_upload_min_bands,
        cfg.app_upload_max_bands, cfg.app_upload_max_per_source))
    converter = KmzToWorldImageConverter(
        KmzReader(cfg.app_upload_kmz_max_entries, cfg.app_upload_kmz_max_uncompressed_mb * MB),
        MosaicComposer(cfg.app_upload_kmz_mosaic_megapixels))
    upload_layer = UploadLayerCommandService(uploads, TemporaryUploadStorage(),
                                             GeoTiffHeaderInspector(), converter, publisher,
                                             policy, cfg.app_upload_workspace, now)

    def withdraw_layer(slug: str, wms_layer: str) -> bool:
        # If GeoServer fails, the exception stops the project deletion (503): the
        # row of a layer that is still published is not deleted.
        publisher.unpublish(LayerName.from_qualified(wms_layer, cfg.app_upload_workspace))
        return uploads.delete(LayerSlug(slug))

    # --- projects and reports -----------------------------------------------------------
    project_queries = ProjectQueryService(projects)
    context = FlightContext(project_queries, flights)
    report_storage = DiskReportStorage(cfg.reports_directory)
    extractor = PdfReportExtractor(connection, report_storage.relative)

    # --- semantic search ----------------------------------------------------------------
    index = PgVectorIndex(connection)
    embeddings = OllamaEmbeddings(ollama, cfg.app_rag_dimension)
    indexer = ReportIndexer(SqlReportSource(connection, report_storage.absolute), embeddings,
                            index, RequestTranslator(REPORT_LANGUAGE))

    reports = ReportCommandService(project_queries, report_storage, extractor, flights, tasks,
                                   indexer, cfg.max_report_size, cfg.app_reports_preview_minutes)
    flight_queries = FlightQueryService(project_queries, context, extractor, rasters)
    chat = ReportChatService(embeddings, index, OllamaAnswerWriter(ollama),
                             SqlConversations(connection), flight_queries.require_chat_available,
                             RequestTranslator, cfg.app_rag_retrieved_fragments,
                             cfg.app_rag_max_distance)

    return Services(
        settings=cfg,
        raster_layers=RasterLayerQueryService(raster_layers),
        pixels=PixelQueryService(
            CatalogAndUploads(raster_layers, uploads),
            GeoServerFeatureInfo(geoserver_reader, cfg.app_geoserver_pixel_window,
                                 cfg.app_geoserver_default_gsd_cm),
            PixelSampleAssembler(NoDataPixelPolicy(), UtmConverter()), now),
        project_queries=project_queries,
        project_commands=ProjectCommandService(projects),
        delete_project=DeleteProjectCommandService(projects, rasters, withdraw_layer,
                                                   report_storage, t),
        project_uploads=ProjectUploadCommandService(project_queries, reports, upload_layer,
                                                    flights, rasters),
        reports=reports,
        flights=flight_queries,
        flight_context=context,
        project_summary=ProjectSummaryQueryService(project_queries, rasters, extractor,
                                                   GeoJsonPoliticalDivision(),
                                                   OllamaSummaryWriter(ollama), t),
        chat=chat,
        indexer=indexer,
        extractor=extractor,
        report_storage=report_storage,
        ollama=ollama,
        geoserver_reader=geoserver_reader,
        tasks=tasks,
    )


@lru_cache(maxsize=1)
def services() -> Services:
    return build()
