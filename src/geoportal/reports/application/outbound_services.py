"""Ports of the reports context."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, BinaryIO, Protocol
from uuid import UUID

from geoportal.reports.domain.model.value_objects import FlightReference, PublishedRaster
from geoportal.shared.domain.messages import Message


@dataclass(frozen=True)
class StoredReport:
    path: Path
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class Preview:
    """PDF uploaded but NOT confirmed yet. It lives in a waiting area and expires."""

    token: UUID
    project_id: int
    path: Path
    original_name: str
    sha256: str
    size_bytes: int
    created_at: datetime
    inspection: dict[str, Any]


class ReportStorage(Protocol):
    def save(self, project_id: int, report_id: UUID, content: BinaryIO,
             limit_bytes: int) -> StoredReport: ...

    def archive(self, project_id: int, report_id: UUID) -> Path | None:
        """Renames with a timestamp. The original PDFs are never deleted when replaced."""

    def delete(self, project_id: int, report_id: UUID) -> None: ...

    def path_of(self, project_id: int, report_id: UUID) -> Path | None: ...

    def absolute(self, relative: str) -> Path:
        """Resolves a stored path, confined to the reports directory."""

    # --- preview ------------------------------------------------------------------
    def save_preview(self, project_id: int, content: BinaryIO, original_name: str,
                     limit_bytes: int) -> Preview: ...

    def annotate_preview(self, preview: Preview) -> None:
        """Persists the inspection result next to the waiting PDF."""

    def preview(self, project_id: int, token: UUID) -> Preview | None: ...

    def promote_preview(self, preview: Preview, report_id: UUID) -> StoredReport:
        """Moves the waiting PDF to its final place."""

    def discard_preview(self, project_id: int, token: UUID) -> bool: ...

    def purge_previews(self, older_than_minutes: int) -> int: ...

    def delete_project(self, project_id: int) -> int:
        """Deletes ALL the PDFs of the project (current, replaced and waiting).
        Returns how many PDFs were deleted."""


@dataclass(frozen=True)
class Inspection:
    """What the PDF says about itself, read without persisting anything."""

    ok: bool
    error_code: str | None = None
    error_message: str | None = None
    flight_code: str | None = None
    zone: str | None = None
    version: str | None = None
    capture_date: date | None = None
    source_folder: str | None = None
    template_version: str | None = None
    generated_at: datetime | None = None
    page_count: int = 0
    image_count: int = 0
    images_ok: int = 0
    images_failed: int = 0
    images_pending: int = 0
    facts: list[dict[str, Any]] = field(default_factory=list)
    assets: dict[str, str] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)


class ReportExtractor(Protocol):
    """Reading of the PDF and persistence of what is extracted (`rag` schema)."""

    def inspect(self, path: Path) -> Inspection: ...

    def register_pending(self, *, external_id: UUID, flight_id: int, project_id: int,
                         path: Path, filename: str) -> int:
        """Reserves the row as PENDING (replacing the previous one of the flight)."""

    def process(self, report_id: int, flight_id: int, project_id: int, path: Path) -> bool:
        """Extracts and persists. It does not propagate: if it fails, the report
        is left FAILED. Returns `True` if the report ended READY."""

    def delete_report(self, flight_id: int) -> tuple[UUID, str] | None:
        """Deletes the report of the flight (cascade: facts, rows, fragments)."""

    def status(self, flight_id: int) -> dict[str, Any] | None: ...

    def ready_report(self, flight_id: int) -> dict[str, Any] | None:
        """Internal id, external_id, path and index status of the READY report, or None."""

    def flights(self, project_id: int) -> list[dict[str, Any]]: ...

    def geojson(self, flight_id: int) -> dict[str, Any]: ...

    def facts(self, flight_id: int) -> list[dict[str, Any]]: ...

    def assets(self, flight_id: int) -> dict[str, str]: ...

    def bounding_box(self, flight_id: int) -> dict[str, float] | None: ...


class ProjectFlights(Protocol):
    def by_id(self, project_id: int, flight_id: int) -> FlightReference | None: ...

    def by_code(self, project_id: int, code: str) -> FlightReference | None: ...

    def find_or_create(self, project_id: int, code: str, zone: str | None,
                       version: str | None, captured_on: date | None,
                       source_folder: str | None) -> tuple[FlightReference, bool]: ...

    def count(self, project_id: int) -> int: ...

    def single(self, project_id: int) -> FlightReference | None: ...


@dataclass(frozen=True)
class ProjectLayer:
    slug: str
    title: str
    wms_layer: str
    native_srid: int
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
    gsd_cm: Decimal | None
    flight_id: int | None
    flight_code: str | None
    captured_on: date | None
    product_type: str
    data_type: str | None
    bands: int


@dataclass(frozen=True)
class ProjectEnvelope:
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
    center_lon: float
    center_lat: float
    area_ha: float


class ProjectRasters(Protocol):
    def rasters_of(self, flight_id: int) -> list[PublishedRaster]: ...

    def layers_of_project(self, project_id: int) -> list[ProjectLayer]: ...

    def link(self, slug: str, flight_id: int, project_id: int) -> bool: ...

    def envelope_of_project(self, project_id: int) -> ProjectEnvelope | None: ...


@dataclass(frozen=True)
class Narrative:
    text: str
    from_model: bool
    verified: bool
    reason: Message | None


class SummaryWriter(Protocol):
    def write(self, facts: dict[str, Any], reference: str, language: str) -> Narrative: ...


class BackgroundTasks(Protocol):
    def submit(self, function, *arguments) -> None:
        """Runs without blocking the response (the upload answers 201/202 immediately)."""


class AfterExtraction(Protocol):
    def __call__(self, report_id: int, flight_id: int, project_id: int) -> None:
        """What follows a READY extraction: the semantic indexing."""
