"""API of projects."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path

from geoportal.container import Services, services
from geoportal.projects.interfaces.rest.access import Editor
from geoportal.projects.interfaces.rest.resources import (
    CreateProjectResource,
    UpdateProjectResource,
)
from geoportal.projects.interfaces.rest.transform import (
    project_resource,
    project_summary_resource,
)
from geoportal.shared.interfaces.rest.localization import localized_json

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/projects", tags=["Projects"])

ProjectId = Annotated[int, Path(ge=1)]


@router.get("", summary="Lists the projects with their flights, reports and layers",
            description="The public sees the published ones; a publisher also sees their "
                        "drafts, and the administrator sees everything.")
def get_all(s: Services = Depends(services)):
    q = s.project_queries
    return localized_json([project_summary_resource(p, q.can_edit(p.project))
                           for p in q.get_all()])


@router.post("", status_code=201, summary="Creates a project (as a draft)",
             description="Needs a signed-in publisher or the administrator, who becomes its "
                         "owner. The URL identifier is derived from the name; if it exists, it "
                         "is numbered.")
def create(resource: CreateProjectResource, s: Services = Depends(services)):
    project = s.project_commands.create(resource.name, resource.description)
    log.info("Project %s created: «%s»", project.id, project.name)
    return localized_json(project_resource(project, True), status_code=201,
                          headers={"Location": f"/api/v1/projects/{project.id}"})


@router.put("/{project_id}", summary="Edits the name and description of a project")
def update(project_id: ProjectId, resource: UpdateProjectResource, _: Editor,
           s: Services = Depends(services)):
    project = s.project_commands.update(project_id, resource.name, resource.description)
    return localized_json(project_resource(project, True))


@router.put("/{project_id}/publication", summary="Publishes the project: everyone can see it")
def publish(project_id: ProjectId, _: Editor, s: Services = Depends(services)):
    project = s.project_commands.publish(project_id)
    log.info("Project %s published", project_id)
    return localized_json(project_resource(project, True))


@router.delete("/{project_id}/publication",
               summary="Withdraws the publication: back to draft, only for its owner")
def unpublish(project_id: ProjectId, _: Editor, s: Services = Depends(services)):
    project = s.project_commands.unpublish(project_id)
    log.info("Project %s back to draft", project_id)
    return localized_json(project_resource(project, True))


@router.delete("/{project_id}", summary="Deletes a project and everything in it",
               description="Withdraws its layers from GeoServer (publication and files) and "
                           "deletes flights, reports, extracted data, semantic index fragments, "
                           "chat conversations and its PDF files.")
def delete(project_id: ProjectId, _: Editor, s: Services = Depends(services)):
    return localized_json(s.delete_project.handle(project_id))
