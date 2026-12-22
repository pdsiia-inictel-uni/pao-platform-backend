"""Exceptions of the projects context."""

from __future__ import annotations

from geoportal.shared.domain.exceptions import Forbidden, ResourceNotFound, Unauthenticated


class ProjectNotFound(ResourceNotFound):
    def __init__(self, project_id: int) -> None:
        super().__init__("project.not-found", project_id=project_id)


class ProjectNotEditable(Forbidden):
    """It can be seen, but it belongs to another publisher."""

    def __init__(self, project_id: int) -> None:
        super().__init__("project.not-yours", project_id=project_id)


class PublisherRequired(Unauthenticated):
    def __init__(self) -> None:
        super().__init__("auth.required")
