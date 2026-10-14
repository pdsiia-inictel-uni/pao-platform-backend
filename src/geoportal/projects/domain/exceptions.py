"""Exceptions of the projects context."""

from __future__ import annotations

from geoportal.shared.domain.exceptions import ResourceNotFound


class ProjectNotFound(ResourceNotFound):
    def __init__(self, project_id: int) -> None:
        super().__init__("project.not-found", project_id=project_id)
