"""FastAPI application: modular monolith of the geoportal.

    uvicorn geoportal.main:app --port 8000
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from geoportal.catalog.interfaces.rest import layers_controller
from geoportal.container import services
from geoportal.geoservices.infrastructure.geoserver.rest_client import geoserver_reachable
from geoportal.knowledge.interfaces.rest import chat_controller
from geoportal.projects.interfaces.rest import projects_controller
from geoportal.reports.interfaces.rest import flights_controller, reports_controller
from geoportal.shared.infrastructure.configuration import MB, settings
from geoportal.shared.infrastructure.database import close_pool, database_reachable, open_pool
from geoportal.shared.interfaces.rest import error_handlers
from geoportal.shared.interfaces.rest.middleware import (
    ClientQuota,
    LanguageMiddleware,
    RequestRateLimit,
    SecurityHeaders,
    UploadLimit,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("geoportal")


@asynccontextmanager
async def lifespan(_: FastAPI):
    open_pool()  # startup fails if the database does not answer
    s = services()
    log.info("Geoportal ready; PDF reports in %s; layers in GeoServer (%s)",
             s.settings.reports_directory, s.settings.app_upload_workspace)
    yield
    s.tasks.close()
    close_pool()


def create_app() -> FastAPI:
    cfg = settings()
    docs = cfg.app_docs_enabled
    app = FastAPI(
        title="Aguajal geoportal — API",
        version="v1",
        description=("Catalog of orthophotos and raster value queries, projects, upload of PDF "
                     "reports (with preview) and KMZ/GeoTIFF layers, per-image results and a chat "
                     "with semantic search over the PDF of a flight.\n\nMessages follow the "
                     "`Accept-Language` header (English by default, Spanish supported).\n\nOpen "
                     "access, subject to a per-IP quota."),
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/docs/openapi.json" if docs else None,
    )

    # Order: the last one added is the outermost. The security headers wrap
    # everything, including the 413/429 answers of the limiters, and the
    # language is resolved before any of them writes a message.
    app.add_middleware(CORSMiddleware, allow_origins=cfg.cors_origins, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                       allow_headers=["Content-Type", "Accept", "Accept-Language", "Origin",
                                      "X-Requested-With"],
                       expose_headers=["Content-Language"],
                       max_age=3600)
    app.add_middleware(
        UploadLimit, enabled=cfg.app_rate_limit_enabled,
        quota=ClientQuota(cfg.app_rate_limit_upload_capacity, cfg.app_rate_limit_upload_period,
                          cfg.app_rate_limit_max_clients),
        concurrent=cfg.app_upload_max_concurrent,
        # The combined upload accepts PDF + layer; the others, only a PDF.
        max_size=lambda path: (cfg.max_upload_size + cfg.max_report_size + 5 * MB
                               if path.endswith("/uploads") else cfg.max_report_size + MB),
        general_max_size=2 * MB)
    app.add_middleware(
        RequestRateLimit, enabled=cfg.app_rate_limit_enabled,
        quota=ClientQuota(cfg.app_rate_limit_capacity, cfg.app_rate_limit_period,
                          cfg.app_rate_limit_max_clients))
    app.add_middleware(LanguageMiddleware)
    app.add_middleware(SecurityHeaders)

    error_handlers.register(app)
    for controller in (layers_controller, projects_controller, reports_controller,
                       flights_controller, chat_controller):
        app.include_router(controller.router)

    # --- health -------------------------------------------------------------------
    @app.get("/actuator/health/liveness", include_in_schema=False)
    def liveness():
        # GeoServer or the database being down does not mean this process must
        # restart: the container probe only looks at this.
        return {"status": "UP"}

    @app.get("/actuator/health/readiness", include_in_schema=False)
    def readiness():
        s = services()
        state = {"db": database_reachable(), "geoserver": geoserver_reachable(s.geoserver_reader)}
        up = all(state.values())
        return JSONResponse({"status": "UP" if up else "DOWN",
                             "components": {k: "UP" if v else "DOWN" for k, v in state.items()}},
                            status_code=200 if up else 503)

    @app.get("/health", tags=["Operations"], summary="Health of the service and its dependencies")
    def health():
        s = services()
        return {"status": "UP" if database_reachable() else "DOWN",
                "db": database_reachable(),
                "geoserver": geoserver_reachable(s.geoserver_reader),
                "ollama": s.ollama.reachable(),
                "model": s.ollama.model,
                "embeddingModel": s.ollama.embedding_model}

    if docs:
        @app.get("/swagger-ui.html", include_in_schema=False)
        def swagger():
            return RedirectResponse("/docs")

    return app


app = create_app()
