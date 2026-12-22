"""Repositories of the projects context."""

from __future__ import annotations

from typing import Protocol

from geoportal.projects.domain.model.aggregates import (
    Project,
    ProjectStatus,
    ProjectWithSummary,
)
from geoportal.shared.domain.viewer import Viewer


class ProjectRepository(Protocol):
    def find_all(self, viewer: Viewer | None) -> list[ProjectWithSummary]:
        """The published projects, plus the drafts the viewer may edit."""

    def find_by_id(self, project_id: int) -> Project | None: ...

    def exists_by_slug(self, slug: str) -> bool: ...

    def save(self, project: Project, slug: str, owner_id: str) -> Project: ...

    def update(self, project_id: int, name: str, description: str | None) -> Project: ...

    def set_status(self, project_id: int, status: ProjectStatus) -> Project: ...

    def ids_owned_by(self, owner_id: str) -> list[int]: ...

    def adopt_orphans(self, owner_id: str) -> int:
        """Gives the projects without owner (created before there were users)."""

    def delete(self, project_id: int) -> bool: ...

    def contents(self, project_id: int) -> dict[str, int]:
        """How many flights, reports, fragments and messages it has (to report the deletion)."""
