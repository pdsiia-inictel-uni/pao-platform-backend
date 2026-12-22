"""API of the flights of a project: report, status, pages and results."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import FileResponse, JSONResponse, Response

from geoportal.container import Services, services
from geoportal.projects.interfaces.rest.access import Editor
from geoportal.reports.domain.exceptions import FlightNotFound
from geoportal.reports.infrastructure.rendering.pages import page_png
from geoportal.reports.interfaces.rest.reports_controller import png_response
from geoportal.shared.interfaces.rest.localization import localized_json

router = APIRouter(prefix="/api/v1/projects/{project_id}/flights", tags=["Flights"])

ProjectId = Annotated[int, Path(ge=1)]
FlightId = Annotated[int, Path(ge=1)]
PageNumber = Annotated[int, Path(ge=1, le=500)]


@router.get("", summary="Flights of the project and the state of their report and index")
def get_all(project_id: ProjectId, s: Services = Depends(services)):
    return localized_json(s.flights.flights(project_id))


@router.get("/{flight_id}/report/status",
            summary="State of the report, of its indexing and chat availability")
def get_report_status(project_id: ProjectId, flight_id: FlightId, s: Services = Depends(services)):
    return localized_json(s.flights.status(project_id, flight_id))


@router.delete("/{flight_id}/report", status_code=204,
               summary="Deletes the PDF report, with its flight, results and chat")
def delete_report(project_id: ProjectId, _: Editor, flight_id: FlightId,
                  s: Services = Depends(services)):
    s.reports.delete(project_id, flight_id)
    return Response(status_code=204)


@router.get("/{flight_id}/report/pages/{number}", response_class=FileResponse,
            summary="Page of the confirmed report, rendered as PNG (for the chat citations)")
def get_report_page(project_id: ProjectId, flight_id: FlightId, number: PageNumber,
                    s: Services = Depends(services)):
    flight = s.flight_context.require(project_id, flight_id)
    report = s.extractor.ready_report(flight.id)
    if report is None:
        raise FlightNotFound("flight.no-report", flight=flight.code)
    path = s.report_storage.absolute(report["file_path"])
    return png_response(page_png(path, number, path.parent))


@router.get("/{flight_id}/image-results.geojson", summary="Results per image")
def get_image_results(project_id: ProjectId, flight_id: FlightId, s: Services = Depends(services)):
    return JSONResponse(s.flights.geojson(project_id, flight_id), media_type="application/geo+json")
