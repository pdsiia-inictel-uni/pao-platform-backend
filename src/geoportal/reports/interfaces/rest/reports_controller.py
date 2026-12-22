"""API of the report preview, the combined upload and the project summary."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, Path, Request, UploadFile

from geoportal.container import Services, services
from geoportal.projects.interfaces.rest.access import Editor
from geoportal.reports.domain.exceptions import ReportRejected
from geoportal.shared.interfaces.rest.localization import localized_json
from geoportal.shared.interfaces.rest.responses import client_ip

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["Reports"])

ProjectId = Annotated[int, Path(ge=1)]


def has_file(file: UploadFile | None) -> bool:
    return file is not None and bool(file.filename)


@router.post("/reports/previews", summary="Reads a flight report without registering it",
             description="Validates the `datos_vuelo.json` of Telepalma and returns the flight it "
                         "declares, its figures and its warnings, to review them before uploading "
                         "it. Nothing is stored.")
def preview(project_id: ProjectId, _: Editor, report: UploadFile = File(...),
            s: Services = Depends(services)):
    if not has_file(report):
        raise ReportRejected("upload.no-file-received")
    return localized_json(s.reports.preview(project_id, report.file, report.filename))


@router.post("/uploads", status_code=201, summary="Uploads the flight report, the KML layer, or both",
             description="Multipart: `report` (`datos_vuelo.json` of Telepalma, optional), `layer` "
                         "(KML, optional). The semantic index is built in the background and the "
                         "chat is enabled when it finishes. 409 if the project already has its "
                         "report or its KML: one of each. A report that could not be processed "
                         "gives its place to the new one.")
def upload(project_id: ProjectId, _: Editor, request: Request,
           report: UploadFile | None = File(default=None),
           layer: UploadFile | None = File(default=None),
           s: Services = Depends(services)):
    with_report, with_layer = has_file(report), has_file(layer)
    result = s.project_uploads.handle(
        project_id,
        (report.file, report.filename) if with_report else None,
        (layer.file, layer.filename) if with_layer else None,
        client_ip(request.headers, request.client.host if request.client else None))
    log.info("Upload in project %s: report=%s layer=%s flight=%s", project_id, with_report,
             with_layer, result["flightCode"])
    return localized_json(result, status_code=201)


@router.get("/summary", summary="Location, layers and chat state")
def get_summary(project_id: ProjectId, s: Services = Depends(services)):
    return localized_json(s.project_summary.summary(project_id))
