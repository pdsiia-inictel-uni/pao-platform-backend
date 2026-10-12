"""Aplicación FastAPI: monolito modular del geoportal.

    uvicorn geoportal.main:app --port 8000
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from geoportal.compartido.infrastructure.config import MB, ajustes
from geoportal.compartido.infrastructure.db import abrir_pool, cerrar_pool, db_alcanzable
from geoportal.compartido.interfaces import errores
from geoportal.compartido.interfaces.middleware import (
    CabecerasDeSeguridad,
    CuotaPorCliente,
    LimiteDePeticiones,
    LimiteDeSubidas,
)
from geoportal.contenedor import servicios
from geoportal.contextos.catalogo.interfaces import rest as catalogo
from geoportal.contextos.conocimiento.interfaces import rest as conocimiento
from geoportal.contextos.geoservicios.infrastructure.geoserver import geoserver_alcanzable
from geoportal.contextos.proyectos.interfaces import rest as proyectos
from geoportal.contextos.reportes.interfaces import rest as reportes

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("geoportal")


@asynccontextmanager
async def ciclo_de_vida(_: FastAPI):
    abrir_pool()  # falla el arranque si la base no responde
    s = servicios()
    log.info("Geoportal listo; reportes PDF en %s; capas en GeoServer (%s)",
             s.ajustes.directorio_reportes, s.ajustes.app_carga_workspace)
    yield
    s.tareas.cerrar()
    cerrar_pool()


def crear_app() -> FastAPI:
    cfg = ajustes()
    documentacion = cfg.app_documentacion_habilitada
    app = FastAPI(
        title="Geoportal de aguajales — API",
        version="v1",
        description=("Catálogo de ortofotos y consulta de valores ráster, proyectos, subida de "
                     "reportes PDF (con vista previa) y capas KMZ/GeoTIFF, resultados por imagen y "
                     "chat con búsqueda semántica sobre el PDF de un vuelo.\n\nAcceso libre, sujeto "
                     "a una cuota por dirección IP."),
        lifespan=ciclo_de_vida,
        docs_url="/docs" if documentacion else None,
        redoc_url=None,
        openapi_url="/docs/openapi.json" if documentacion else None,
    )

    # Orden: el último añadido es el más externo. Las cabeceras de seguridad
    # envuelven todo, incluidas las respuestas 413/429 de los limitadores.
    app.add_middleware(CORSMiddleware, allow_origins=cfg.origenes_cors, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                       allow_headers=["Content-Type", "Accept", "Origin", "X-Requested-With"],
                       max_age=3600)
    app.add_middleware(
        LimiteDeSubidas, habilitado=cfg.app_rate_limit_habilitado,
        cuota=CuotaPorCliente(cfg.app_rate_limit_subidas_capacidad,
                              cfg.app_rate_limit_subidas_periodo, cfg.app_rate_limit_max_clientes),
        concurrentes=cfg.app_carga_max_concurrentes,
        # La subida combinada admite PDF + capa; las demás, solo un PDF.
        tamano_maximo=lambda ruta: (cfg.tamano_maximo_carga + cfg.tamano_maximo_reporte + 5 * MB
                                    if ruta.endswith("/carga") else cfg.tamano_maximo_reporte + MB),
        tamano_maximo_general=2 * MB)
    app.add_middleware(
        LimiteDePeticiones, habilitado=cfg.app_rate_limit_habilitado,
        cuota=CuotaPorCliente(cfg.app_rate_limit_capacidad, cfg.app_rate_limit_periodo,
                              cfg.app_rate_limit_max_clientes))
    app.add_middleware(CabecerasDeSeguridad)

    errores.registrar(app)
    for modulo in (catalogo, proyectos, reportes, conocimiento):
        app.include_router(modulo.router)

    # --- salud ------------------------------------------------------------------
    @app.get("/actuator/health/liveness", include_in_schema=False)
    def vivo():
        # Que GeoServer o la base de datos estén caídos no significa que este
        # proceso deba reiniciarse: la sonda del contenedor solo mira esto.
        return {"status": "UP"}

    @app.get("/actuator/health/readiness", include_in_schema=False)
    def listo():
        s = servicios()
        estado = {"db": db_alcanzable(), "geoserver": geoserver_alcanzable(s.geoserver_lectura)}
        arriba = all(estado.values())
        return JSONResponse({"status": "UP" if arriba else "DOWN",
                             "components": {k: "UP" if v else "DOWN" for k, v in estado.items()}},
                            status_code=200 if arriba else 503)

    @app.get("/health", tags=["Operación"], summary="Salud del servicio y sus dependencias")
    def salud():
        s = servicios()
        return {"status": "UP" if db_alcanzable() else "DOWN",
                "db": db_alcanzable(),
                "geoserver": geoserver_alcanzable(s.geoserver_lectura),
                "ollama": s.ollama.alcanzable(),
                "modelo": s.ollama.modelo,
                "modeloEmbeddings": s.ollama.modelo_embeddings}

    if documentacion:
        @app.get("/swagger-ui.html", include_in_schema=False)
        def swagger():
            return RedirectResponse("/docs")

    return app


app = crear_app()
