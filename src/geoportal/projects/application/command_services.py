"""Commands of the projects context."""

from __future__ import annotations

import logging
from typing import Any

from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.projects.domain.exceptions import ProjectNotFound, PublisherRequired
from geoportal.projects.domain.model.aggregates import Project, ProjectStatus
from geoportal.projects.domain.repositories import ProjectRepository
from geoportal.projects.domain.services import slug_from
from geoportal.shared.application.i18n import Translator
from geoportal.shared.domain.exceptions import Forbidden

log = logging.getLogger(__name__)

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


class DeleteProjectCommandService:
    """Deletes a project and EVERYTHING that belongs to it (the database cascades)."""

    def __init__(self, projects: ProjectRepository, t: Translator) -> None:
        self._projects = projects
        self._t = t

    def handle(self, project_id: int) -> dict[str, Any]:
        if self._projects.find_by_id(project_id) is None:
            raise ProjectNotFound(project_id)
        contents = self._projects.contents(project_id)
        if not self._projects.delete(project_id):
            raise ProjectNotFound(project_id)

        log.info("Project %s deleted: %d layer(s), %d flight(s), %d report(s), %d fragment(s), "
                 "%d message(s)", project_id, contents["vector_layers"], contents["flights"],
                 contents["reports"], contents["fragments"], contents["messages"])
        t = self._t
        parts = [t(f"project.deleted.{key}", count=contents[name]) for key, name in (
            ("vector-layers", "vector_layers"), ("reports", "reports"), ("fragments", "fragments"))
            if contents[name]]
        return {
            "deleted": True,
            "vectorLayers": contents["vector_layers"],
            "flights": contents["flights"],
            "reports": contents["reports"],
            "fragments": contents["fragments"],
            "chatMessages": contents["messages"],
            "message": t("project.deleted.with", parts=t.join(parts)) if parts
            else t("project.deleted"),
        }
