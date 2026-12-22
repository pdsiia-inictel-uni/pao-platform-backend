"""Assemblers from project entities to REST resources."""

from __future__ import annotations

from typing import Any

from geoportal.projects.domain.model.aggregates import Project, ProjectWithSummary


def project_resource(p: Project, can_edit: bool, flights: int = 0, with_report: int = 0,
                     layers: int = 0, vector_layers: int = 0) -> dict[str, Any]:
    return {"id": p.id, "slug": p.slug, "name": p.name, "description": p.description,
            "createdAt": p.created_at, "status": p.status.value, "publishedAt": p.published_at,
            # The owner's name is public (it signs the publication); their id and email are not.
            "ownerName": p.owner_name, "canEdit": can_edit,
            "flights": flights, "withReport": with_report, "layers": layers,
            "vectorLayers": vector_layers}


def project_summary_resource(s: ProjectWithSummary, can_edit: bool) -> dict[str, Any]:
    return project_resource(s.project, can_edit, s.flights, s.with_report, s.layers,
                            s.vector_layers)
