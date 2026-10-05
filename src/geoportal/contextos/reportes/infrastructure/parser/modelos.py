"""
Estructuras que devuelve el parser.

Deliberadamente reflejan el esquema `rag` de CLAUDE.md §5, para que la FASE 2
sea una traducción mecánica y no una reinterpretación. Lo que aquí es `None`
allí es `NULL`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any


class CodigoError:
    """Códigos que van a `rag.report.error_code`."""

    PLANTILLA_DESCONOCIDA = "PLANTILLA_DESCONOCIDA"
    PDF_ILEGIBLE = "PDF_ILEGIBLE"


class CodigoAdvertencia:
    """Códigos de advertencia NO fatales, que van a `rag.report.warnings`."""

    CAMPO_ILEGIBLE = "CAMPO_ILEGIBLE"
    HECHO_AUSENTE = "HECHO_AUSENTE"
    INCONSISTENCIA_CONTEO = "INCONSISTENCIA_CONTEO"
    FECHA_DISCREPANTE = "FECHA_DISCREPANTE"
    GPS_ILEGIBLE = "GPS_ILEGIBLE"
    FILA_NO_RECONOCIDA = "FILA_NO_RECONOCIDA"


@dataclass(frozen=True)
class Advertencia:
    codigo: str
    mensaje: str
    detalle: dict[str, Any] = field(default_factory=dict)


@dataclass
class Vuelo:
    flight_code: str | None
    zone: str | None
    version: str | None
    capture_date: date | None
    source_folder: str | None


@dataclass
class HechoResumen:
    """Una fila de `rag.summary_fact`.

    `confidence = 0.0` con `numeric_value = None` es la forma que tiene el
    sistema de decir «esto estaba en el reporte pero no se pudo leer». Es un
    estado distinto de «no estaba», y el chat debe poder distinguirlos (§9).
    """

    fact_key: str
    fact_value: str | None
    numeric_value: Decimal | None
    unit: str | None
    confidence: float
    raw_source_text: str | None


@dataclass
class ResultadoImagen:
    """Una fila de `rag.image_result`.

    Para `estado = FALLO`, cobertura/área/árboles son `None` — nunca 0. El
    reporte escribe «-» y eso significa «no se pudo medir», no «midió cero».
    La coordenada, en cambio, SÍ viene y sí se conserva: es lo que permite ver
    en el mapa dónde quedaron los huecos de procesamiento.
    """

    image_index: int
    filename: str
    usar: bool | None
    estado: str
    cobertura_pct: Decimal | None
    area_m2: Decimal | None
    arboles_count: int | None
    lat: Decimal | None
    lon: Decimal | None


@dataclass
class Asset:
    asset_type: str
    filename: str


@dataclass
class Reporte:
    """Resultado completo de una extracción."""

    status: str  # READY | FAILED
    template_version: str | None
    generated_at: datetime | None
    page_count: int
    vuelo: Vuelo | None = None
    summary_facts: list[HechoResumen] = field(default_factory=list)
    image_results: list[ResultadoImagen] = field(default_factory=list)
    assets: list[Asset] = field(default_factory=list)
    warnings: list[Advertencia] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    raw_text: str = ""

    def hecho(self, fact_key: str) -> HechoResumen | None:
        """Atajo de lectura, sobre todo para los tests."""
        return next((h for h in self.summary_facts if h.fact_key == fact_key), None)
