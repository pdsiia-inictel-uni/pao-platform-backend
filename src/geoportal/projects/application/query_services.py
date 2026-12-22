"""Queries of the projects context."""

from __future__ import annotations

from collections.abc import Callable

from geoportal.projects.domain.exceptions import (
    ProjectNotEditable,
    ProjectNotFound,
    PublisherRequired,
)
from geoportal.projects.domain.model.aggregates import Project, ProjectWithSummary
from geoportal.projects.domain.repositories import ProjectRepository
from geoportal.projects.domain.services import can_edit, can_view
from geoportal.shared.domain.viewer import Viewer


class ProjectQueryService:
    def __init__(self, repository: ProjectRepository,
                 viewer: Callable[[], Viewer | None] = lambda: None) -> None:
        self._repository = repository
        self._viewer = viewer

    def viewer(self) -> Viewer | None:
        return self._viewer()

    def get_all(self) -> list[ProjectWithSummary]:
        return self._repository.find_all(self._viewer())

    def require(self, project_id: int) -> Project:
        """Isolation boundary: every route under a project starts here."""
        project = self._repository.find_by_id(project_id)
        if project is None or not can_view(project, self._viewer()):
            raise ProjectNotFound(project_id)
        return project

    def require_editable(self, project_id: int) -> Project:
        """For every change: upload, link, publish, delete…"""
        viewer = self._viewer()
        if viewer is None:
            raise PublisherRequired()
        project = self.require(project_id)
        if not can_edit(project, viewer):
            raise ProjectNotEditable(project_id)
        return project

    def can_edit(self, project: Project) -> bool:
        return can_edit(project, self._viewer())
