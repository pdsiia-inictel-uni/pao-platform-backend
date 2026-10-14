"""Commands of the reports context: preview, confirmation, uploads and deletion.

PDF FLOW
--------------------------------------------------------------------------
  1. PREVIEW: the PDF is saved in a waiting area and read completely, without
     touching the database. The user sees its pages and what was extracted
     (flight, figures, warnings) BEFORE anything is registered.
  2. CONFIRM: only then is the flight created (or reused), the previous report
     archived, the PDF moved to its final place, and the extraction and, after
     it, the semantic indexing start in the background.
  3. When the report is extracted and indexed, the chat about the PDF is enabled.
Discarding the preview deletes the file without a trace.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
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
    ProjectRasters,
    ReportExtractor,
    ReportStorage,
)
from geoportal.reports.application.query_services import facts_with_labels, warnings_as_messages
from geoportal.reports.domain.exceptions import PreviewNotFound, ReportRejected
from geoportal.reports.domain.model.value_objects import FlightReference
from geoportal.reports.domain.services import sanitized_filename
from geoportal.shared.application.i18n import Translator
from geoportal.shared.domain.messages import Message
from geoportal.uploads.application.command_services import UploadedFile, UploadLayerCommandService
from geoportal.uploads.domain.model.value_objects import ProductType

log = logging.getLogger(__name__)


def _rejection(inspection: Inspection) -> ReportRejected:
    if inspection.error_code == "UNKNOWN_TEMPLATE":
        return ReportRejected("report.unknown-template")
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


# ---------------------------------------------------------------------------
#  Preview and confirmation
# ---------------------------------------------------------------------------
class ReportCommandService:
    def __init__(self, projects: ProjectQueryService, storage: ReportStorage,
                 extractor: ReportExtractor, flights: ProjectFlights,
                 tasks: BackgroundTasks, after_extraction: AfterExtraction,
                 max_size: int, preview_minutes: int) -> None:
        self._projects = projects
        self._storage = storage
        self._extractor = extractor
        self._flights = flights
        self._tasks = tasks
        self._after_extraction = after_extraction
        self._max_size = max_size
        self._minutes = preview_minutes

    # --- 1. preview -------------------------------------------------------------
    def preview(self, project_id: int, content: BinaryIO, name: str | None) -> dict[str, Any]:
        self._projects.require(project_id)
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
        return {
            "token": str(preview.token),
            "fileName": preview.original_name,
            "sizeBytes": preview.size_bytes,
            "sha256": preview.sha256,
            "createdAt": preview.created_at,
            "expiresAt": preview.created_at + timedelta(minutes=self._minutes),
            **i,
            "facts": facts_with_labels(i["facts"]),
            "warnings": warnings_as_messages(i["warnings"]),
            "flight": {**i["flight"], "exists": flight is not None,
                       "flightId": flight.id if flight else None, "hasReport": has_report},
            "notes": notes,
        }

    # --- 2. confirmation ----------------------------------------------------------
    def confirm(self, project_id: int, token: UUID,
                target_flight: FlightReference | None = None) -> dict[str, Any]:
        preview = self._require_preview(project_id, token)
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

        archived = None
        previous = self._extractor.delete_report(target_flight.id)
        if previous is not None:
            path = self._storage.archive(project_id, previous[0])
            archived = path.name if path else None
            notes.append(Message.of("confirm.note.previous-archived", flight=target_flight.code))

        report_id = uuid4()
        stored = self._storage.promote_preview(preview, report_id)
        try:
            internal_id = self._extractor.register_pending(
                external_id=report_id, flight_id=target_flight.id, project_id=project_id,
                path=stored.path, filename=preview.original_name)
        except Exception:
            self._storage.delete(project_id, report_id)
            raise
        self._tasks.submit(self.process, internal_id, target_flight.id, project_id, stored.path)
        log.info("Report %s confirmed in project %s (flight %s, %s images)", report_id,
                 project_id, target_flight.code, i["images"]["total"])
        return {
            "flightId": target_flight.id,
            "flightCode": target_flight.code,
            "flightCreated": created,
            "report": {"reportId": str(report_id), "status": "PENDING",
                       "sizeBytes": stored.size_bytes,
                       "images": i["images"]["total"],
                       "archivedPreviousFile": archived},
            "layer": None,
            "notes": notes,
        }

    def process(self, report_id: int, flight_id: int, project_id: int, path: Path) -> None:
        """Extraction and, if it ends READY, the semantic indexing."""
        if self._extractor.process(report_id, flight_id, project_id, path):
            self._after_extraction(report_id, flight_id, project_id)

    # --- direct replacement on an existing flight -----------------------------------
    def upload_to_flight(self, project_id: int, flight: FlightReference, flight_code: str,
                         content: BinaryIO, name: str | None) -> dict[str, Any]:
        if flight_code != flight.code:
            raise ReportRejected("report.flight-code-mismatch", code=flight_code,
                                 flight_id=flight.id, flight=flight.code)
        preview = self.preview(project_id, content, name)
        result = self.confirm(project_id, UUID(preview["token"]), flight)
        if preview["flight"]["code"] != flight.code:
            result["notes"].append(Message.of("confirm.note.pdf-of-other-flight",
                                              pdf_flight=preview["flight"]["code"],
                                              flight=flight.code))
        return {"reportId": result["report"]["reportId"], "status": "PENDING",
                "sha256": preview["sha256"], "sizeBytes": preview["sizeBytes"],
                "archivedPreviousFile": result["report"]["archivedPreviousFile"],
                "notes": result["notes"],
                "message": Message.of("report.processing")}


# ---------------------------------------------------------------------------
#  Combined upload (PDF and/or layer in a single request)
# ---------------------------------------------------------------------------
class ProjectUploadCommandService:
    """PDF and/or layer in a single gesture.

    A PDF that arrives here is confirmed without preview (whoever uses this
    route already decided). The user interface uses the preview for the PDF and
    this route only for the layer.
    """

    def __init__(self, projects: ProjectQueryService, reports: ReportCommandService,
                 upload_layer: UploadLayerCommandService, flights: ProjectFlights,
                 rasters: ProjectRasters) -> None:
        self._projects = projects
        self._reports = reports
        self._upload_layer = upload_layer
        self._flights = flights
        self._rasters = rasters

    def handle(self, project_id: int, report: tuple[BinaryIO, str | None] | None,
               layer: tuple[BinaryIO, str | None, int] | None, product: ProductType,
               source_ip: str | None) -> dict[str, Any]:
        self._projects.require(project_id)
        if report is None and layer is None:
            raise ReportRejected("upload.no-file")

        accepted = None
        if layer is not None:
            content, name, size = layer
            accepted = self._upload_layer.handle(UploadedFile(
                name, size, content, source_ip, product, project_id))

        result: dict[str, Any] = {"flightId": None, "flightCode": None, "flightCreated": False,
                                  "report": None, "layer": None, "notes": []}
        if report is not None:
            preview = self._reports.preview(project_id, report[0], report[1])
            result = self._reports.confirm(project_id, UUID(preview["token"]))

        if accepted is not None:
            slug = accepted.upload.slug.value
            notes = result["notes"]
            flight = (self._flights.by_id(project_id, result["flightId"])
                      if result["flightId"] else self._flight_for_lone_layer(project_id, notes))
            if flight is not None:
                if self._rasters.link(slug, flight.id, project_id):
                    result["flightId"], result["flightCode"] = flight.id, flight.code
                else:
                    notes.append(Message.of("upload.note.link-failed", flight=flight.code))
            result["layer"] = {"slug": slug, "title": accepted.upload.title,
                               "warnings": accepted.warnings}
            notes.extend(accepted.warnings)
        return result

    def _flight_for_lone_layer(self, project_id: int, notes: list[Message]
                               ) -> FlightReference | None:
        count = self._flights.count(project_id)
        if count == 0:
            notes.append(Message.of("upload.note.no-flight-yet"))
            return None
        if count > 1:
            notes.append(Message.of("upload.note.several-flights", count=count))
            return None
        return self._flights.single(project_id)


# ---------------------------------------------------------------------------
#  Delete a project
# ---------------------------------------------------------------------------
class DeleteProjectCommandService:
    """Deletes a project and EVERYTHING that belongs to it, leaving no orphans.

    Order, and why:
      1. Layers: they are withdrawn from GeoServer —publication and files— and
         their row is deleted. If GeoServer does not answer, the deletion STOPS
         and the project is kept: deleting it anyway would leave published
         layers without an owner and no way to withdraw them from the app.
      2. Database: deleting the project removes in cascade its flights, reports,
         figures, per-image results, fragments with their vectors (pgvector) and
         chat conversations.
      3. PDF files: the project folder (current and replaced reports) and its
         pending previews. It goes after the database so a failure there does
         not leave rows pointing to files already deleted.
    """

    def __init__(self, projects: ProjectRepository, rasters: ProjectRasters,
                 withdraw_layer: Callable[[str, str], bool], storage: ReportStorage,
                 t: Translator) -> None:
        self._projects = projects
        self._rasters = rasters
        self._withdraw_layer = withdraw_layer
        self._storage = storage
        self._t = t

    def handle(self, project_id: int) -> dict[str, Any]:
        if self._projects.find_by_id(project_id) is None:
            raise ProjectNotFound(project_id)
        contents = self._projects.contents(project_id)

        withdrawn = sum(1 for layer in self._rasters.layers_of_project(project_id)
                        if self._withdraw_layer(layer.slug, layer.wms_layer))

        if not self._projects.delete(project_id):
            raise ProjectNotFound(project_id)

        try:
            pdfs = self._storage.delete_project(project_id)
        except OSError:
            log.exception("The PDFs of project %s could not be deleted", project_id)
            pdfs = 0

        log.info("Project %s deleted: %d layer(s), %d flight(s), %d report(s), %d PDF, "
                 "%d fragment(s), %d message(s)", project_id, withdrawn, contents["flights"],
                 contents["reports"], pdfs, contents["fragments"], contents["messages"])
        t = self._t
        parts = [t("project.deleted.layers", count=withdrawn)] if withdrawn else []
        if contents["reports"] or pdfs:
            parts.append(t("project.deleted.reports", reports=contents["reports"], pdfs=pdfs))
        if contents["fragments"]:
            parts.append(t("project.deleted.fragments", count=contents["fragments"]))
        return {
            "deleted": True,
            "withdrawnLayers": withdrawn,
            "flights": contents["flights"],
            "reports": contents["reports"],
            "deletedPdfs": pdfs,
            "fragments": contents["fragments"],
            "chatMessages": contents["messages"],
            "message": t("project.deleted") if not parts
            else t("project.deleted.with", parts=t.join(parts)),
        }
