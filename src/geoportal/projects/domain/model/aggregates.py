"""Project: the user's working folder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from geoportal.shared.domain.exceptions import InvalidDomainValue

MAX_NAME_LENGTH = 120
MAX_DESCRIPTION_LENGTH = 2000


class ProjectStatus(str, Enum):
    #: Seen only by its owner and the administrator, while it is being prepared.
    DRAFT = "DRAFT"
    #: Seen by everyone, read only.
    PUBLISHED = "PUBLISHED"


@dataclass(frozen=True)
class Project:
    id: int | None
    slug: str | None
    name: str
    description: str | None
    created_at: datetime | None
    owner_id: str | None = None
    owner_name: str | None = None
    status: ProjectStatus = ProjectStatus.DRAFT
    published_at: datetime | None = None

    @property
    def published(self) -> bool:
        return self.status is ProjectStatus.PUBLISHED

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
    vector_layers: int = 0
