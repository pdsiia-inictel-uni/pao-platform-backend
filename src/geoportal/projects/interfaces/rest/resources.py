"""Request resources of the projects API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class CreateProjectResource(BaseModel):
    """The limits (120 / 2000) are validated by the domain, with translated messages."""

    name: str | None = Field(default=None, description="Up to 120 characters")
    description: str | None = Field(default=None, description="Optional, up to 2000 characters")


class UpdateProjectResource(CreateProjectResource):
    """Name and description. The URL identifier (slug) does not change."""
