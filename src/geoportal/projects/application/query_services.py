"""Queries of the projects context."""

from __future__ import annotations

from geoportal.projects.domain.exceptions import ProjectNotFound
from geoportal.projects.domain.model.aggregates import Project, ProjectWithSummary
from geoportal.projects.domain.repositories import ProjectRepository


class ProjectQueryService:
    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def get_all(self) -> list[ProjectWithSummary]:
        return self._repository.find_all()

    def require(self, project_id: int) -> Project:
        """Isolation boundary: every route under a project starts here."""
        project = self._repository.find_by_id(project_id)
        if project is None:
            raise ProjectNotFound(project_id)
        return project
