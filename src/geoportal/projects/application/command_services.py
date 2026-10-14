"""Commands of the projects context."""

from __future__ import annotations

from geoportal.projects.domain.model.aggregates import Project
from geoportal.projects.domain.repositories import ProjectRepository
from geoportal.projects.domain.services import slug_from

_MAX_ATTEMPTS = 100


class ProjectCommandService:
    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def create(self, name: str | None, description: str | None) -> Project:
        """If the slug already exists it is numbered («-2», «-3»…) instead of
        rejected: two campaigns can legitimately share a name."""
        project = Project.new(name, description)
        base = slug_from(project.name)
        slug, n = base, 2
        while self._repository.exists_by_slug(slug) and n <= _MAX_ATTEMPTS:
            slug, n = f"{base}-{n}", n + 1
        if self._repository.exists_by_slug(slug):
            raise RuntimeError(f"no free identifier could be derived for «{name}»")
        return self._repository.save(project, slug)
