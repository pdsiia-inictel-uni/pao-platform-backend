"""API of the report preview, the combined upload, the project layers and its summary."""

from __future__ import annotations

import logging
from pathlib import Path as FilePath
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Path, Request, UploadFile
from fastapi.responses import FileResponse, Response

from geoportal.container import Services, services
from geoportal.reports.domain.exceptions import ReportRejected
from geoportal.reports.infrastructure.rendering.pages import page_png
from geoportal.shared.interfaces.rest.localization import localized_json
from geoportal.shared.interfaces.rest.responses import client_ip
from geoportal.uploads.domain.model.value_objects import ProductType

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["Reports"])

ProjectId = Annotated[int, Path(ge=1)]
PageNumber = Annotated[int, Path(ge=1, le=500)]


def has_file(file: UploadFile | None) -> bool:
    return file is not None and bool(file.filename) and (file.size or 0) > 0


def png_response(path: FilePath) -> FileResponse:
    return FileResponse(path, media_type="image/png",
                        headers={"Cache-Control": "private, max-age=3600"})


# ---------------------------------------------------------------------------
#  PDF preview → confirmation
# ---------------------------------------------------------------------------
@router.post("/reports/previews", status_code=201, tags=["PDF preview"],
             summary="Uploads a PDF to the waiting area and returns its preview",
             description="It registers nothing: it reads the PDF and returns the flight it "
                         "declares, its figures, its warnings and the number of pages, to review "
                         "them before confirming.")
def create_preview(project_id: ProjectId, report: UploadFile = File(...),
                   s: Services = Depends(services)):
    if not has_file(report):
        raise ReportRejected("upload.no-file-received")
    return localized_json(s.reports.preview(project_id, report.file, report.filename),
                          status_code=201)


@router.get("/reports/previews/{token}", tags=["PDF preview"],
            summary="Queries a pending preview again")
def get_preview(project_id: ProjectId, token: UUID, s: Services = Depends(services)):
    return localized_json(s.reports.get_preview(project_id, token))


@router.get("/reports/previews/{token}/pages/{number}", tags=["PDF preview"],
            summary="Page of the preview rendered as PNG", response_class=FileResponse)
def get_preview_page(project_id: ProjectId, token: UUID, number: PageNumber,
                     s: Services = Depends(services)):
    path = s.reports.preview_path(project_id, token)
    return png_response(page_png(path, number, path.parent))


@router.post("/reports/previews/{token}/confirm", status_code=201, tags=["PDF preview"],
             summary="Confirms the reviewed PDF",
             description="Registers the flight if it did not exist, archives the previous "
                         "report and starts the extraction and the semantic indexing. The chat "
                         "is enabled when they finish.")
def confirm_preview(project_id: ProjectId, token: UUID, s: Services = Depends(services)):
    return localized_json(s.reports.confirm(project_id, token), status_code=201)


@router.delete("/reports/previews/{token}", status_code=204, tags=["PDF preview"],
               summary="Discards the preview without registering anything")
def discard_preview(project_id: ProjectId, token: UUID, s: Services = Depends(services)):
    s.reports.discard(project_id, token)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
#  Combined upload and project layers
# ---------------------------------------------------------------------------
@router.post("/uploads", status_code=201, summary="Uploads the PDF report, the layer, or both",
             description="Multipart: `report` (PDF, optional), `layer` (GeoTIFF or KMZ, optional) "
                         "and `type` (ORTHOMOSAIC, VEGETATION_INDEX, HEATMAP, SATELLITE_IMAGE).")
def upload(project_id: ProjectId, request: Request,
           report: UploadFile | None = File(default=None),
           layer: UploadFile | None = File(default=None),
           type: str | None = Form(default=None), s: Services = Depends(services)):  # noqa: A002
    with_report, with_layer = has_file(report), has_file(layer)
    product = ProductType.parse(type)
    result = s.project_uploads.handle(
        project_id,
        (report.file, report.filename) if with_report else None,
        (layer.file, layer.filename, layer.size or 0) if with_layer else None,
        product,
        client_ip(request.headers, request.client.host if request.client else None))
    log.info("Upload in project %s: report=%s layer=%s flight=%s", project_id, with_report,
             with_layer, result["flightCode"])
    return localized_json(result, status_code=201)


@router.get("/layers", summary="Layers of the project, with their type and representation")
def get_layers(project_id: ProjectId, s: Services = Depends(services)):
    return localized_json(s.flights.layers(project_id))


@router.get("/summary", summary="Location, layers, area and chat state")
def get_summary(project_id: ProjectId, s: Services = Depends(services)):
    return localized_json(s.project_summary.summary(project_id))


@router.get("/summary/narrative", summary="The same summary in prose, verified")
def get_narrative(project_id: ProjectId, s: Services = Depends(services)):
    return localized_json(s.project_summary.narrative(project_id))
