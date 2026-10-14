"""API of projects."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path

from geoportal.container import Services, services
from geoportal.projects.interfaces.rest.resources import CreateProjectResource
from geoportal.projects.interfaces.rest.transform import (
    project_resource,
    project_summary_resource,
)
from geoportal.shared.interfaces.rest.localization import localized_json

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/projects", tags=["Projects"])

ProjectId = Annotated[int, Path(ge=1)]


@router.get("", summary="Lists the projects with their flights, reports and layers")
def get_all(s: Services = Depends(services)):
    return localized_json([project_summary_resource(p) for p in s.project_queries.get_all()])


@router.post("", status_code=201, summary="Creates a project",
             description="The URL identifier is derived from the name; if it exists, it is numbered.")
def create(resource: CreateProjectResource, s: Services = Depends(services)):
    project = s.project_commands.create(resource.name, resource.description)
    log.info("Project %s created: «%s»", project.id, project.name)
    return localized_json(project_resource(project), status_code=201,
                          headers={"Location": f"/api/v1/projects/{project.id}"})


@router.delete("/{project_id}", summary="Deletes a project and everything in it",
               description="Withdraws its layers from GeoServer (publication and files) and "
                           "deletes flights, reports, extracted data, semantic index fragments, "
                           "chat conversations and its PDF files.")
def delete(project_id: ProjectId, s: Services = Depends(services)):
    return localized_json(s.delete_project.handle(project_id))
