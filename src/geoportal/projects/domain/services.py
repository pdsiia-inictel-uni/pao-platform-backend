"""Domain services of the projects context."""

from __future__ import annotations

import re
import unicodedata

from geoportal.projects.domain.model.aggregates import Project
from geoportal.shared.domain.viewer import Viewer


def slug_from(name: str) -> str:
    """«Aguajales de Parinari 2025» → «aguajales-de-parinari-2025»."""
    without_marks = "".join(c for c in unicodedata.normalize("NFD", name)
                            if unicodedata.category(c) != "Mn")
    base = re.sub(r"[^a-z0-9]+", "-", without_marks.lower()).strip("-")
    if len(base) < 3:
        base = "project-" + base
    base = base.strip("-") if len(base) <= 60 else base[:60].rstrip("-")
    return base


def can_edit(project: Project, viewer: Viewer | None) -> bool:
    """The administrator edits everything; a publisher, only what they own."""
    return (viewer is not None and viewer.ready
            and (viewer.is_admin or viewer.user_id == project.owner_id))


def can_view(project: Project, viewer: Viewer | None) -> bool:
    """A published project is public; a draft, only for whoever can edit it."""
    return project.published or can_edit(project, viewer)
