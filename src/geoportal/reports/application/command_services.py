"""Commands of the reports context: preview, upload and deletion."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, BinaryIO

from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.reports.application.outbound_services import (
    BackgroundTasks,
    ProjectFlights,
    ReportIndexing,
    ReportReader,
    ReportRepository,
)
from geoportal.reports.domain.exceptions import (
    FlightNotFound,
    ReportAlreadyUploaded,
    ReportRejected,
)
from geoportal.reports.domain.model.flight_report import FlightReport
from geoportal.reports.domain.services import can_be_replaced, palm_mismatch, sanitized_filename
from geoportal.shared.domain.messages import Message
from geoportal.vectors.application.command_services import (
    AcceptedVector,
    UploadedVector,
    VectorLayerCommandService,
)
from geoportal.vectors.application.query_services import VectorLayerQueryService

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CheckedReport:
    """A valid report that the project can receive, not registered yet."""

    report: FlightReport
    filename: str
    size_bytes: int
    replaces: list[int]


class ReportCommandService:
    def __init__(self, projects: ProjectQueryService, reader: ReportReader,
                 reports: ReportRepository, flights: ProjectFlights, tasks: BackgroundTasks,
                 index: ReportIndexing, max_size: int, vectors: VectorLayerQueryService) -> None:
        self._projects = projects
        self._reader = reader
        self._reports = reports
        self._flights = flights
        self._tasks = tasks
        self._index = index
        self._max_size = max_size
        self._vectors = vectors

    def check(self, project_id: int, content: BinaryIO, name: str | None) -> CheckedReport:
        """Reads and validates the file in memory. Nothing is stored."""
        self._projects.require(project_id)
        with_report = [f for f in self._reports.flights(project_id) if f["reportId"]]
        if not all(can_be_replaced(f["indexStatus"]) for f in with_report):
            raise ReportAlreadyUploaded()
        data = content.read(self._max_size + 1)
        if not data:
            raise ReportRejected("report.empty")
        if len(data) > self._max_size:
            raise ReportRejected("report.too-large")
        return CheckedReport(self._reader.read(data), sanitized_filename(name), len(data),
                             [f["flightId"] for f in with_report])

    def preview(self, project_id: int, content: BinaryIO, name: str | None) -> dict[str, Any]:
        """What the file says, for the user to review before uploading it."""
        checked = self.check(project_id, content, name)
        r = checked.report
        note = ("preview.note.report-will-be-replaced" if checked.replaces
                else "preview.note.flight-will-be-created")
        mismatch = palm_mismatch(r.palms, self._vectors.palms_by_species(project_id))
        return {
            "fileName": checked.filename,
            "sizeBytes": checked.size_bytes,
            "generatedAt": r.generated_at,
            "flight": {"code": r.flight_code, "zone": r.zone, "version": r.version,
                       "capturedOn": r.captured_on, "sourceFolder": r.source_folder},
            "images": {"total": r.photos_total, "ok": len(r.photos), "failed": r.photos_skipped},
            "facts": [{"key": f.key, "label": Message.of(f"fact.{f.key}"), "value": f.value,
                       "unit": f.unit} for f in r.facts],
            "warnings": [mismatch] if mismatch else [],
            "notes": [Message.of(note, flight=r.flight_code)],
        }

    def register(self, project_id: int, checked: CheckedReport) -> dict[str, Any]:
        """Saves the report; its semantic index is built in the background."""
        r = checked.report
        saved = self._reports.register(project_id, r, checked.filename, checked.replaces)
        self._tasks.submit(self._index, saved.id, saved.flight_id, project_id)
        log.info("Report %s registered in project %s (flight %s, %d images)", saved.external_id,
                 project_id, r.flight_code, r.photos_total)
        notes = [Message.of("report.note.flight-created", flight=r.flight_code)]
        if checked.replaces:
            notes.append(Message.of("report.note.previous-deleted"))
        return {
            "flightId": saved.flight_id,
            "flightCode": r.flight_code,
            "report": {"reportId": str(saved.external_id), "sizeBytes": checked.size_bytes,
                       "images": r.photos_total},
            "notes": notes,
        }

    def layer_mismatch(self, project_id: int) -> Message | None:
        """Compares the report of the project, if it has one, with its KML layer."""
        for flight in self._reports.flights(project_id):
            if flight["reportId"] and (palms := self._reports.palms(flight["flightId"])):
                return palm_mismatch(palms, self._vectors.palms_by_species(project_id))
        return None

    def delete(self, project_id: int, flight_id: int) -> None:
        """Everything read from the report, including its flight and its chat."""
        self._projects.require(project_id)
        flight = self._flights.by_id(project_id, flight_id)
        if flight is None:
            raise FlightNotFound("flight.not-found", flight_id=flight_id, project_id=project_id)
        if self._reports.index_status(flight.id) is None:
            raise FlightNotFound("flight.no-report", flight=flight.code)
        self._flights.delete(project_id, flight.id)
        log.info("Report of flight %s deleted from project %s", flight.code, project_id)


class ProjectUploadCommandService:
    """Flight report and/or KML layer in a single gesture."""

    def __init__(self, projects: ProjectQueryService, reports: ReportCommandService,
                 upload_vector: VectorLayerCommandService) -> None:
        self._projects = projects
        self._reports = reports
        self._upload_vector = upload_vector

    def handle(self, project_id: int, report: tuple[BinaryIO, str | None] | None,
               layer: tuple[BinaryIO, str | None] | None, source_ip: str | None) -> dict[str, Any]:
        self._projects.require(project_id)
        if report is None and layer is None:
            raise ReportRejected("upload.no-file")
        # Before touching the layer: a rejected report must not leave half an upload.
        checked = self._reports.check(project_id, *report) if report is not None else None

        vector = None
        if layer is not None:
            vector = self._upload_vector.upload(
                UploadedVector(layer[1], layer[0], source_ip, project_id))

        result: dict[str, Any] = {"flightId": None, "flightCode": None, "report": None,
                                  "notes": []}
        if checked is not None:
            result = self._reports.register(project_id, checked)
        result["layer"] = self._layer(vector) if vector is not None else None
        if vector is not None:
            result["notes"] += [Message.of("kml.note.added", count=vector.layer.feature_count),
                                *vector.warnings]
        if (mismatch := self._reports.layer_mismatch(project_id)) is not None:
            result["notes"].append(mismatch)
        return result

    @staticmethod
    def _layer(vector: AcceptedVector) -> dict[str, Any]:
        layer = vector.layer
        return {"slug": layer.slug.value, "title": layer.title,
                "features": layer.feature_count, "warnings": vector.warnings}
