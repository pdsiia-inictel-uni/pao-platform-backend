"""Configuración por variables de entorno (archivo `.env` en desarrollo).

Las credenciales no tienen valor por defecto: si faltan, el proceso no arranca.
Es preferible un fallo en el despliegue a un servicio en pie con una credencial
vacía o apuntando a la base equivocada.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MB = 1024 * 1024


class Ajustes(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ---- Base de datos ------------------------------------------------------
    database_url: str
    database_pool_max: int = Field(default=10, ge=1)

    # ---- GeoServer ----------------------------------------------------------
    app_geoserver_url: str
    app_geoserver_user: str
    app_geoserver_password: str
    app_geoserver_workspace: str = "inictel"
    app_geoserver_ventana_pixeles: int = 101
    app_geoserver_gsd_defecto_cm: float = 50.0
    app_geoserver_timeout_conexion: float = 3.0
    app_geoserver_timeout_lectura: float = 8.0

    # ---- Cargas -------------------------------------------------------------
    app_carga_workspace: str = "cargas"
    app_carga_geoserver_user: str
    app_carga_geoserver_password: str
    app_carga_directorio: Path = Path("./data/cargas")
    app_carga_tamano_maximo_mb: int = Field(default=200, ge=1)
    app_carga_megapixeles_maximos: int = Field(default=800, ge=1)
    app_carga_bandas_minimas: int = Field(default=3, ge=1)
    app_carga_bandas_maximas: int = Field(default=4, ge=1)
    app_carga_kmz_max_entradas: int = Field(default=1024, ge=1)
    app_carga_kmz_tamano_descomprimido_mb: int = Field(default=400, ge=1)
    app_carga_kmz_megapixeles_mosaico: int = Field(default=64, ge=1)
    app_carga_max_por_origen: int = Field(default=50, ge=1)
    app_carga_max_concurrentes: int = Field(default=2, ge=1)
    app_carga_timeout_publicacion: float = 300.0

    # ---- Reportes -----------------------------------------------------------
    app_reportes_directorio: Path = Path("./data/reports")
    app_reportes_tamano_maximo_mb: int = Field(default=25, ge=1)
    app_reportes_previa_minutos: int = Field(default=60, ge=1)

    # ---- Ollama -------------------------------------------------------------
    app_ollama_url: str = "http://localhost:11434"
    app_ollama_modelo: str = "gemma4:e2b"
    app_ollama_modelo_embeddings: str = "embeddinggemma"
    app_ollama_timeout_chat: float = 180.0

    # ---- RAG ----------------------------------------------------------------
    app_rag_dimension: int = 768
    app_rag_fragmentos_recuperados: int = Field(default=6, ge=1, le=30)
    app_rag_distancia_maxima: float = Field(default=0.65, gt=0, le=2)

    # ---- HTTP ---------------------------------------------------------------
    app_cors_allowed_origins: str = "http://localhost:4200"
    app_rate_limit_habilitado: bool = True
    app_rate_limit_capacidad: int = Field(default=120, ge=1)
    app_rate_limit_periodo: float = 60.0
    app_rate_limit_max_clientes: int = Field(default=10000, ge=1)
    app_rate_limit_subidas_capacidad: int = Field(default=3, ge=1)
    app_rate_limit_subidas_periodo: float = 600.0
    app_documentacion_habilitada: bool = True

    @field_validator("app_geoserver_ventana_pixeles")
    @classmethod
    def _impar(cls, valor: int) -> int:
        if valor <= 0 or valor % 2 == 0:
            raise ValueError("la ventana de muestreo debe ser impar para que el píxel central exista")
        return valor

    @field_validator("app_geoserver_url", "app_ollama_url")
    @classmethod
    def _sin_barra_final(cls, valor: str) -> str:
        return valor.rstrip("/")

    @field_validator("app_cors_allowed_origins")
    @classmethod
    def _sin_comodin(cls, valor: str) -> str:
        if "*" in valor:
            raise ValueError("CORS no admite comodines: liste los orígenes explícitamente")
        return valor

    # ---- Derivados ------------------------------------------------------------
    @property
    def origenes_cors(self) -> list[str]:
        return [o.strip() for o in self.app_cors_allowed_origins.split(",") if o.strip()]

    @property
    def directorio_cargas(self) -> Path:
        return self.app_carga_directorio.expanduser().resolve()

    @property
    def directorio_reportes(self) -> Path:
        return self.app_reportes_directorio.expanduser().resolve()

    @property
    def tamano_maximo_carga(self) -> int:
        return self.app_carga_tamano_maximo_mb * MB

    @property
    def tamano_maximo_reporte(self) -> int:
        return self.app_reportes_tamano_maximo_mb * MB

    @property
    def dsn_sqlalchemy(self) -> str:
        """El mismo DSN en la forma que entiende SQLAlchemy (solo para Alembic)."""
        for prefijo in ("postgresql://", "postgres://"):
            if self.database_url.startswith(prefijo):
                return "postgresql+psycopg://" + self.database_url[len(prefijo):]
        return self.database_url


@lru_cache(maxsize=1)
def ajustes() -> Ajustes:
    return Ajustes()  # type: ignore[call-arg]
