"""Ports of the reports context."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, BinaryIO, Protocol
from uuid import UUID

from geoportal.reports.domain.model.value_objects import FlightReference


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

    def delete(self, project_id: int, report_id: UUID) -> None:
        """The PDF, its rendered pages and any archived copy of the project."""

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
        """Deletes ALL the PDFs of the project (current and waiting)."""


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
                         path: Path, filename: str,
                         replaces: Sequence[int] = ()) -> tuple[int, list[UUID]]:
        """Reserves the row as PENDING and, at once, removes the failed reports it replaces.

        Returns its id and the external ids of the removed ones. Raises `ReportAlreadyUploaded` if the project already has one."""

    def process(self, report_id: int, flight_id: int, project_id: int, path: Path) -> bool:
        """Extracts and persists."""

    def status(self, flight_id: int) -> dict[str, Any] | None: ...

    def ready_report(self, flight_id: int) -> dict[str, Any] | None:
        """Internal id, external_id, path and index status of the READY report, or None."""

    def flights(self, project_id: int) -> list[dict[str, Any]]: ...

    def geojson(self, flight_id: int) -> dict[str, Any]: ...

    def facts(self, flight_id: int) -> list[dict[str, Any]]: ...

    def bounding_box(self, flight_id: int) -> dict[str, float] | None: ...


class ProjectFlights(Protocol):
    def by_id(self, project_id: int, flight_id: int) -> FlightReference | None: ...

    def by_code(self, project_id: int, code: str) -> FlightReference | None: ...

    def find_or_create(self, project_id: int, code: str, zone: str | None,
                       version: str | None, captured_on: date | None,
                       source_folder: str | None) -> tuple[FlightReference, bool]: ...

    def delete(self, project_id: int, flight_id: int) -> bool:
        """With its report, index and chat (cascade)."""


class BackgroundTasks(Protocol):
    def submit(self, function, *arguments) -> None:
        """Runs without blocking the response (the upload answers 201/202 immediately)."""


class AfterExtraction(Protocol):
    def __call__(self, report_id: int, flight_id: int, project_id: int) -> None:
        """What follows a READY extraction: the semantic indexing."""
