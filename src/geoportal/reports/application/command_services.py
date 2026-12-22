"""Commands of the reports context: preview, confirmation, uploads and deletion."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID, uuid4

from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.projects.domain.exceptions import ProjectNotFound
from geoportal.projects.domain.repositories import ProjectRepository
from geoportal.reports.application.outbound_services import (
    AfterExtraction,
    BackgroundTasks,
    Inspection,
    Preview,
    ProjectFlights,
    ReportExtractor,
    ReportStorage,
)
from geoportal.reports.application.query_services import facts_with_labels, warnings_as_messages
from geoportal.reports.domain.exceptions import (
    FlightNotFound,
    PreviewNotFound,
    ReportAlreadyUploaded,
    ReportRejected,
)
from geoportal.reports.domain.model.value_objects import PALM_SPECIES, FlightReference
from geoportal.reports.domain.services import can_be_replaced, palm_mismatch, sanitized_filename
from geoportal.shared.application.i18n import Translator
from geoportal.shared.domain.messages import Message
from geoportal.vectors.application.command_services import (
    AcceptedVector,
    UploadedVector,
    VectorLayerCommandService,
)
from geoportal.vectors.application.query_services import VectorLayerQueryService

log = logging.getLogger(__name__)


def _rejection(inspection: Inspection) -> ReportRejected:
    if inspection.error_code == "UNKNOWN_TEMPLATE":
        return ReportRejected("report.unknown-template")
    if inspection.error_code == "UNSUPPORTED_VERSION":
        return ReportRejected("report.unsupported-version", version=inspection.error_message or "?")
    if inspection.error_code == "INVALID_DATA":
        return ReportRejected("report.invalid-data", detail=inspection.error_message or "?")
    return ReportRejected("report.unreadable",
                          detail=inspection.error_message or "unrecognized format")


def _date(value: Any) -> date | None:
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _inspection_resource(i: Inspection) -> dict[str, Any]:
    """Storable form of the inspection (it is kept next to the waiting PDF)."""
    return {
        "flight": {"code": i.flight_code, "zone": i.zone, "version": i.version,
                   "capturedOn": i.capture_date.isoformat() if i.capture_date else None,
                   "sourceFolder": i.source_folder},
        "template": i.template_version,
        "generatedAt": i.generated_at.isoformat() if i.generated_at else None,
        "pages": i.page_count,
        "images": {"total": i.image_count, "ok": i.images_ok, "failed": i.images_failed,
                   "pending": i.images_pending},
        "facts": i.facts,
        "assets": i.assets,
        "warnings": i.warnings,
    }


def _palms(facts: list[dict[str, Any]]) -> dict[str, int]:
    """Palms by species of a Telepalma report; empty for the others. The key is `key` or `factKey`."""
    values = {f.get("key") or f.get("factKey"): f["numericValue"] for f in facts}
    return {s: int(values[f"palms_{s}"]) for s in PALM_SPECIES
            if values.get(f"palms_{s}") is not None}


class ReportCommandService:
    def __init__(self, projects: ProjectQueryService, storage: ReportStorage,
                 extractor: ReportExtractor, flights: ProjectFlights,
                 tasks: BackgroundTasks, after_extraction: AfterExtraction,
                 max_size: int, preview_minutes: int, vectors: VectorLayerQueryService) -> None:
        self._projects = projects
        self._storage = storage
        self._extractor = extractor
        self._flights = flights
        self._tasks = tasks
        self._after_extraction = after_extraction
        self._max_size = max_size
        self._minutes = preview_minutes
        self._vectors = vectors

    def _mismatch(self, project_id: int, facts: list[dict[str, Any]]) -> Message | None:
        palms = _palms(facts)
        return palm_mismatch(palms, self._vectors.palms_by_species(project_id)) if palms else None

    def layer_mismatch(self, project_id: int) -> Message | None:
        """Compares the KML just uploaded with the report the project already had."""
        for flight in self._extractor.flights(project_id):
            if flight["reportStatus"] == "READY":
                return self._mismatch(project_id, self._extractor.facts(flight["flightId"]))
        return None

    def replaceable_flights(self, project_id: int) -> list[int]:
        """Flights whose report failed and may give way. Raises if the project has a valid one."""
        with_report = [f for f in self._extractor.flights(project_id) if f["reportStatus"]]
        if not all(can_be_replaced(f["reportStatus"], f["indexStatus"]) for f in with_report):
            raise ReportAlreadyUploaded()
        return [f["flightId"] for f in with_report]

    # --- 1. preview -------------------------------------------------------------
    def preview(self, project_id: int, content: BinaryIO, name: str | None) -> dict[str, Any]:
        self._projects.require(project_id)
        self.replaceable_flights(project_id)
        purged = self._storage.purge_previews(self._minutes)
        if purged:
            log.info("%d expired previews were discarded", purged)

        preview = self._storage.save_preview(project_id, content, sanitized_filename(name),
                                             self._max_size)
        inspection = self._extractor.inspect(preview.path)
        if not inspection.ok or not inspection.flight_code:
            self._storage.discard_preview(project_id, preview.token)
            raise _rejection(inspection)

        preview = Preview(**{**preview.__dict__, "inspection": _inspection_resource(inspection)})
        self._storage.annotate_preview(preview)
        return self._preview_resource(preview)

    def get_preview(self, project_id: int, token: UUID) -> dict[str, Any]:
        return self._preview_resource(self._require_preview(project_id, token))

    def preview_path(self, project_id: int, token: UUID) -> Path:
        return self._require_preview(project_id, token).path

    def discard(self, project_id: int, token: UUID) -> None:
        self._projects.require(project_id)
        if not self._storage.discard_preview(project_id, token):
            raise PreviewNotFound()

    def _require_preview(self, project_id: int, token: UUID) -> Preview:
        self._projects.require(project_id)
        preview = self._storage.preview(project_id, token)
        if preview is None or not preview.inspection:
            raise PreviewNotFound()
        if datetime.now(preview.created_at.tzinfo) - preview.created_at > timedelta(minutes=self._minutes):
            self._storage.discard_preview(project_id, token)
            raise PreviewNotFound()
        return preview

    def _preview_resource(self, preview: Preview) -> dict[str, Any]:
        i = preview.inspection
        flight = self._flights.by_code(preview.project_id, i["flight"]["code"])
        previous_status = self._extractor.status(flight.id) if flight else None
        has_report = bool(previous_status and previous_status.get("status"))
        notes = []
        if flight is None:
            notes.append(Message.of("preview.note.flight-will-be-created", flight=i["flight"]["code"]))
        elif has_report:
            notes.append(Message.of("preview.note.report-will-be-replaced", flight=flight.code))
        warnings = warnings_as_messages(i["warnings"])
        mismatch = self._mismatch(preview.project_id, i["facts"])
        if mismatch is not None:
            warnings.append({"code": "PALMS_MISMATCH", "message": mismatch, "detail": {}})
        return {
            "token": str(preview.token),
            "fileName": preview.original_name,
            "sizeBytes": preview.size_bytes,
            "sha256": preview.sha256,
            "createdAt": preview.created_at,
            "expiresAt": preview.created_at + timedelta(minutes=self._minutes),
            **i,
            "facts": facts_with_labels(i["facts"]),
            "warnings": warnings,
            "flight": {**i["flight"], "exists": flight is not None,
                       "flightId": flight.id if flight else None, "hasReport": has_report},
            "notes": notes,
        }

    # --- 2. confirmation ----------------------------------------------------------
    def confirm(self, project_id: int, token: UUID,
                target_flight: FlightReference | None = None) -> dict[str, Any]:
        preview = self._require_preview(project_id, token)
        failed_flights = self.replaceable_flights(project_id)
        i = preview.inspection
        notes: list[Message] = []
        created = False
        if target_flight is None:
            f = i["flight"]
            target_flight, created = self._flights.find_or_create(
                project_id, f["code"], f["zone"], f["version"], _date(f["capturedOn"]),
                f["sourceFolder"])
            if created:
                notes.append(Message.of("confirm.note.flight-created", flight=target_flight.code))

        mismatch = self._mismatch(project_id, i["facts"])
        if mismatch is not None:
            notes.append(mismatch)

        report_id = uuid4()
        stored = self._storage.promote_preview(preview, report_id)
        try:
            internal_id, replaced = self._extractor.register_pending(
                external_id=report_id, flight_id=target_flight.id, project_id=project_id,
                path=stored.path, filename=preview.original_name, replaces=failed_flights)
        except Exception:
            self._storage.delete(project_id, report_id)
            raise
        # The new one is registered: nothing of the failed one is kept.
        for previous in replaced:
            self._storage.delete(project_id, previous)
            notes.append(Message.of("confirm.note.previous-deleted"))
        for flight_id in failed_flights:
            if flight_id != target_flight.id:
                self._flights.delete(project_id, flight_id)  # it only existed for that PDF
        self._tasks.submit(self.process, internal_id, target_flight.id, project_id, stored.path)
        log.info("Report %s confirmed in project %s (flight %s, %s images)", report_id,
                 project_id, target_flight.code, i["images"]["total"])
        return {
            "flightId": target_flight.id,
            "flightCode": target_flight.code,
            "flightCreated": created,
            "report": {"reportId": str(report_id), "status": "PENDING",
                       "sizeBytes": stored.size_bytes,
                       "images": i["images"]["total"]},
            "layer": None,
            "notes": notes,
        }

    # --- 3. deletion ----------------------------------------------------------------
    def delete(self, project_id: int, flight_id: int) -> None:
        """The PDF and everything read from it, including its flight and its chat."""
        self._projects.require(project_id)
        flight = self._flights.by_id(project_id, flight_id)
        if flight is None:
            raise FlightNotFound("flight.not-found", flight_id=flight_id, project_id=project_id)
        report = self._extractor.status(flight.id)
        if report is None:
            raise FlightNotFound("flight.no-report", flight=flight.code)
        self._flights.delete(project_id, flight.id)
        self._storage.delete(project_id, report["reportId"])
        log.info("Report %s (flight %s) deleted from project %s", report["reportId"],
                 flight.code, project_id)

    def process(self, report_id: int, flight_id: int, project_id: int, path: Path) -> None:
        """Extraction and, if it ends READY, the semantic indexing."""
        if self._extractor.process(report_id, flight_id, project_id, path):
            self._after_extraction(report_id, flight_id, project_id)


class ProjectUploadCommandService:
    """PDF and/or KML layer in a single gesture."""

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
        if report is not None:
            # Before touching the layer: a rejected PDF must not leave half an upload.
            self._reports.replaceable_flights(project_id)

        vector = None
        if layer is not None:
            vector = self._upload_vector.upload(
                UploadedVector(layer[1], layer[0], source_ip, project_id))

        result: dict[str, Any] = {"flightId": None, "flightCode": None, "flightCreated": False,
                                  "report": None, "layer": None, "notes": []}
        if report is not None:
            preview = self._reports.preview(project_id, report[0], report[1])
            result = self._reports.confirm(project_id, UUID(preview["token"]))

        if vector is not None:
            self._add_vector(result, vector)
            if report is None and (mismatch := self._reports.layer_mismatch(project_id)) is not None:
                result["notes"].append(mismatch)
        return result

    @staticmethod
    def _add_vector(result: dict[str, Any], vector: AcceptedVector) -> None:
        layer = vector.layer
        result["layer"] = {"slug": layer.slug.value, "title": layer.title,
                           "features": layer.feature_count, "warnings": vector.warnings}
        result["notes"].append(Message.of("kml.note.added", count=layer.feature_count))
        result["notes"].extend(vector.warnings)


class DeleteProjectCommandService:
    """Deletes a project and EVERYTHING that belongs to it, leaving no orphans."""

    def __init__(self, projects: ProjectRepository, storage: ReportStorage,
                 t: Translator) -> None:
        self._projects = projects
        self._storage = storage
        self._t = t

    def handle(self, project_id: int) -> dict[str, Any]:
        if self._projects.find_by_id(project_id) is None:
            raise ProjectNotFound(project_id)
        contents = self._projects.contents(project_id)

        if not self._projects.delete(project_id):
            raise ProjectNotFound(project_id)

        try:
            pdfs = self._storage.delete_project(project_id)
        except OSError:
            log.exception("The PDFs of project %s could not be deleted", project_id)
            pdfs = 0

        vector_layers = contents["vector_layers"]
        log.info("Project %s deleted: %d layer(s), %d flight(s), %d report(s), %d PDF, "
                 "%d fragment(s), %d message(s)", project_id, vector_layers, contents["flights"],
                 contents["reports"], pdfs, contents["fragments"], contents["messages"])
        t = self._t
        parts = []
        if vector_layers:
            parts.append(t("project.deleted.vector-layers", count=vector_layers))
        if contents["reports"] or pdfs:
            parts.append(t("project.deleted.reports", reports=contents["reports"], pdfs=pdfs))
        if contents["fragments"]:
            parts.append(t("project.deleted.fragments", count=contents["fragments"]))
        return {
            "deleted": True,
            "vectorLayers": vector_layers,
            "flights": contents["flights"],
            "reports": contents["reports"],
            "deletedPdfs": pdfs,
            "fragments": contents["fragments"],
            "chatMessages": contents["messages"],
            "message": t("project.deleted") if not parts
            else t("project.deleted.with", parts=t.join(parts)),
        }
