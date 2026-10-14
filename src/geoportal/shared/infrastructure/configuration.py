"""Configuration from environment variables (`.env` file in development).

Credentials have no default value: if they are missing, the process does not
start. A failed deployment is better than a running service with an empty
credential or pointing at the wrong database.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MB = 1024 * 1024


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ---- Database -----------------------------------------------------------
    database_url: str
    database_pool_max: int = Field(default=10, ge=1)

    # ---- GeoServer ----------------------------------------------------------
    app_geoserver_url: str
    app_geoserver_user: str
    app_geoserver_password: str
    app_geoserver_workspace: str = "inictel"
    app_geoserver_pixel_window: int = 101
    app_geoserver_default_gsd_cm: float = 50.0
    app_geoserver_connect_timeout: float = 3.0
    app_geoserver_read_timeout: float = 8.0

    # ---- Uploaded layers ----------------------------------------------------
    app_upload_workspace: str = "uploads"
    app_upload_geoserver_user: str
    app_upload_geoserver_password: str
    app_upload_max_size_mb: int = Field(default=200, ge=1)
    app_upload_max_megapixels: int = Field(default=800, ge=1)
    app_upload_min_bands: int = Field(default=3, ge=1)
    app_upload_max_bands: int = Field(default=4, ge=1)
    app_upload_kmz_max_entries: int = Field(default=1024, ge=1)
    app_upload_kmz_max_uncompressed_mb: int = Field(default=400, ge=1)
    app_upload_kmz_mosaic_megapixels: int = Field(default=64, ge=1)
    app_upload_max_per_source: int = Field(default=50, ge=1)
    app_upload_max_concurrent: int = Field(default=2, ge=1)
    app_upload_publish_timeout: float = 300.0

    # ---- Reports ------------------------------------------------------------
    # No default value: the PDFs are kept OUTSIDE the backend, in the given
    # folder (in production, a storage dedicated to reports).
    app_reports_directory: Path
    app_reports_max_size_mb: int = Field(default=25, ge=1)
    app_reports_preview_minutes: int = Field(default=60, ge=1)

    # ---- Ollama -------------------------------------------------------------
    app_ollama_url: str = "http://localhost:11434"
    app_ollama_model: str = "gemma4:e2b"
    app_ollama_embedding_model: str = "embeddinggemma"
    app_ollama_chat_timeout: float = 180.0

    # ---- RAG ----------------------------------------------------------------
    app_rag_dimension: int = 768
    app_rag_retrieved_fragments: int = Field(default=6, ge=1, le=30)
    app_rag_max_distance: float = Field(default=0.65, gt=0, le=2)

    # ---- HTTP ---------------------------------------------------------------
    app_cors_allowed_origins: str = "http://localhost:4200"
    app_rate_limit_enabled: bool = True
    app_rate_limit_capacity: int = Field(default=120, ge=1)
    app_rate_limit_period: float = 60.0
    app_rate_limit_max_clients: int = Field(default=10000, ge=1)
    app_rate_limit_upload_capacity: int = Field(default=3, ge=1)
    app_rate_limit_upload_period: float = 600.0
    app_docs_enabled: bool = True

    @field_validator("app_geoserver_pixel_window")
    @classmethod
    def _odd(cls, value: int) -> int:
        if value <= 0 or value % 2 == 0:
            raise ValueError("the sampling window must be odd so that the central pixel exists")
        return value

    @field_validator("app_geoserver_url", "app_ollama_url")
    @classmethod
    def _no_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("app_cors_allowed_origins")
    @classmethod
    def _no_wildcard(cls, value: str) -> str:
        if "*" in value:
            raise ValueError("CORS does not accept wildcards: list the origins explicitly")
        return value

    # ---- Derived ------------------------------------------------------------
    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.app_cors_allowed_origins.split(",") if o.strip()]

    @property
    def reports_directory(self) -> Path:
        return self.app_reports_directory.expanduser().resolve()

    @property
    def max_upload_size(self) -> int:
        return self.app_upload_max_size_mb * MB

    @property
    def max_report_size(self) -> int:
        return self.app_reports_max_size_mb * MB

    @property
    def sqlalchemy_dsn(self) -> str:
        """The same DSN in the form SQLAlchemy understands (only for Alembic)."""
        for prefix in ("postgresql://", "postgres://"):
            if self.database_url.startswith(prefix):
                return "postgresql+psycopg://" + self.database_url[len(prefix):]
        return self.database_url


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
