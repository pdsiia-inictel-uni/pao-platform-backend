"""Repositories of the projects context."""

from __future__ import annotations

from typing import Protocol

from geoportal.projects.domain.model.aggregates import Project, ProjectWithSummary


class ProjectRepository(Protocol):
    def find_all(self) -> list[ProjectWithSummary]: ...

    def find_by_id(self, project_id: int) -> Project | None: ...

    def exists_by_slug(self, slug: str) -> bool: ...

    def save(self, project: Project, slug: str) -> Project: ...

    def delete(self, project_id: int) -> bool: ...

    def contents(self, project_id: int) -> dict[str, int]:
        """How many flights, reports, fragments and messages it has (to report the deletion)."""
