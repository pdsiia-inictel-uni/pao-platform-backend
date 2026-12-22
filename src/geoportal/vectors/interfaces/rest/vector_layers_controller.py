"""API of the vector layers (KML) of a project."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import JSONResponse, Response

from geoportal.container import Services, services
from geoportal.projects.interfaces.rest.access import Editor
from geoportal.shared.domain.value_objects import SLUG_PATTERN
from geoportal.shared.interfaces.rest.localization import localized_json
from geoportal.vectors.interfaces.rest.transform import vector_layer_resource

router = APIRouter(prefix="/api/v1/projects/{project_id}/vector-layers", tags=["Vector layers"])

ProjectId = Annotated[int, Path(ge=1)]
Slug = Annotated[str, Path(pattern=SLUG_PATTERN)]


@router.get("", summary="Vector layers (KML) of the project")
def get_all(project_id: ProjectId, s: Services = Depends(services)):
    return localized_json([vector_layer_resource(layer, project_id)
                           for layer in s.vector_layers.of_project(project_id)])


@router.get("/{slug}/features.geojson", summary="Features of a vector layer as GeoJSON",
            description="RFC 7946: WGS84, longitude first. `name` and `description` are plain "
                        "text; the `attributes` keep their original text and must be shown as "
                        "text, never interpreted as HTML.")
def get_features(project_id: ProjectId, slug: Slug, s: Services = Depends(services)):
    return JSONResponse(s.vector_layers.feature_collection(project_id, slug),
                        media_type="application/geo+json")


@router.delete("/{slug}", status_code=204, summary="Deletes a vector layer of the project")
def delete(project_id: ProjectId, _: Editor, slug: Slug, s: Services = Depends(services)):
    s.vector_commands.delete(project_id, slug)
    return Response(status_code=204)
