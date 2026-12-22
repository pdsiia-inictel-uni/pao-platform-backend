"""Guard for every route that changes something inside a project."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Path

from geoportal.container import Services, services

ProjectId = Annotated[int, Path(ge=1)]


def project_editor(project_id: ProjectId, s: Services = Depends(services)) -> None:
    """401 for a visitor, 404 for a draft they cannot see, 403 for a project of another publisher."""
    s.project_queries.require_editable(project_id)


#: To add to the signature of a route: `_: Editor`.
Editor = Annotated[None, Depends(project_editor)]
