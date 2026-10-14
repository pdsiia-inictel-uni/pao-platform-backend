"""Assemblers from project entities to REST resources."""

from __future__ import annotations

from typing import Any

from geoportal.projects.domain.model.aggregates import Project, ProjectWithSummary


def project_resource(p: Project, flights: int = 0, with_report: int = 0, layers: int = 0
                     ) -> dict[str, Any]:
    return {"id": p.id, "slug": p.slug, "name": p.name, "description": p.description,
            "createdAt": p.created_at, "flights": flights, "withReport": with_report,
            "layers": layers}


def project_summary_resource(s: ProjectWithSummary) -> dict[str, Any]:
    return project_resource(s.project, s.flights, s.with_report, s.layers)
