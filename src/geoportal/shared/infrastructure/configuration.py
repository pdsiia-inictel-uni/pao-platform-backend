"""Configuration from environment variables (.env file in development)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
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

    # Vector layers (KML)
    app_vector_max_size_mb: int = Field(default=25, ge=1)
    app_vector_max_features: int = Field(default=20_000, ge=1)
    app_vector_max_vertices: int = Field(default=1_000_000, ge=1)

    # Reports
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

    # Users and sessions
    app_admin_email: str | None = None
    app_admin_password: str | None = None
    app_admin_first_names: str = "Administrador"
    app_admin_last_names: str = "del geoportal"
    app_session_hours: int = Field(default=12, ge=1, le=720)
    # True in production (HTTPS): the cookie never travels over plain HTTP.
    app_session_cookie_secure: bool = False
    app_login_max_failures: int = Field(default=5, ge=1)
    app_login_lockout_minutes: int = Field(default=15, ge=1)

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

    @model_validator(mode="after")
    def _secure_cookie_over_https(self) -> Settings:
        if self.served_over_https and not self.app_session_cookie_secure:
            raise ValueError("the geoportal is served over HTTPS (APP_CORS_ALLOWED_ORIGINS): "
                             "set APP_SESSION_COOKIE_SECURE=true")
        return self

    # ---- Derived ------------------------------------------------------------
    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.app_cors_allowed_origins.split(",") if o.strip()]

    @property
    def served_over_https(self) -> bool:
        """True in production: the public origin of the geoportal is HTTPS."""
        return any(o.startswith("https://") for o in self.cors_origins)

    @property
    def reports_directory(self) -> Path:
        return self.app_reports_directory.expanduser().resolve()

    @property
    def max_upload_size(self) -> int:
        return self.app_upload_max_size_mb * MB

    @property
    def max_vector_size(self) -> int:
        return self.app_vector_max_size_mb * MB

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
