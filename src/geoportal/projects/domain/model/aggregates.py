"""Project: the user's working folder.

It groups everything about one area —flights, reports and layers—. It is the
only unit the user names and chooses; the flight sits below it and is deduced
from the PDF itself. Every project is independent: no query crosses into another.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from geoportal.shared.domain.exceptions import InvalidDomainValue

MAX_NAME_LENGTH = 120
MAX_DESCRIPTION_LENGTH = 2000


@dataclass(frozen=True)
class Project:
    id: int | None
    slug: str | None
    name: str
    description: str | None
    created_at: datetime | None

    @staticmethod
    def new(name: str | None, description: str | None) -> Project:
        if name is None or not name.strip():
            raise InvalidDomainValue("project.name-required")
        name = name.strip()
        if len(name) > MAX_NAME_LENGTH:
            raise InvalidDomainValue("project.name-too-long", maximum=MAX_NAME_LENGTH)
        if description is not None:
            description = description.strip() or None
            if description and len(description) > MAX_DESCRIPTION_LENGTH:
                raise InvalidDomainValue("project.description-too-long",
                                         maximum=MAX_DESCRIPTION_LENGTH)
        return Project(None, None, name, description, None)


@dataclass(frozen=True)
class ProjectWithSummary:
    project: Project
    flights: int
    with_report: int
    layers: int
