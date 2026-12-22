"""Commands of the projects context."""

from __future__ import annotations

from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.projects.domain.exceptions import PublisherRequired
from geoportal.projects.domain.model.aggregates import Project, ProjectStatus
from geoportal.projects.domain.repositories import ProjectRepository
from geoportal.projects.domain.services import slug_from
from geoportal.shared.domain.exceptions import Forbidden

_MAX_ATTEMPTS = 100


class ProjectCommandService:
    def __init__(self, repository: ProjectRepository, queries: ProjectQueryService) -> None:
        self._repository = repository
        self._queries = queries

    def create(self, name: str | None, description: str | None) -> Project:
        """It is born as a DRAFT of whoever creates it."""
        viewer = self._queries.viewer()
        if viewer is None:
            raise PublisherRequired()
        if not viewer.ready:
            raise Forbidden("auth.password-change-required")
        project = Project.new(name, description)
        base = slug_from(project.name)
        slug, n = base, 2
        while self._repository.exists_by_slug(slug) and n <= _MAX_ATTEMPTS:
            slug, n = f"{base}-{n}", n + 1
        if self._repository.exists_by_slug(slug):
            raise RuntimeError(f"no free identifier could be derived for «{name}»")
        return self._repository.save(project, slug, viewer.user_id)

    def update(self, project_id: int, name: str | None, description: str | None) -> Project:
        """Name and description; the slug stays, so links keep working."""
        self._queries.require_editable(project_id)
        project = Project.new(name, description)
        return self._repository.update(project_id, project.name, project.description)

    def publish(self, project_id: int) -> Project:
        self._queries.require_editable(project_id)
        return self._repository.set_status(project_id, ProjectStatus.PUBLISHED)

    def unpublish(self, project_id: int) -> Project:
        self._queries.require_editable(project_id)
        return self._repository.set_status(project_id, ProjectStatus.DRAFT)
