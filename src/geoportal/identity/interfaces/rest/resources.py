"""Request resources of the identity API. Limits are checked by the domain."""

from __future__ import annotations

from pydantic import BaseModel, Field


class SignInResource(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    password: str | None = Field(default=None, max_length=256)


class ProfileResource(BaseModel):
    firstNames: str | None = Field(default=None, max_length=200)  # noqa: N815
    lastNames: str | None = Field(default=None, max_length=200)  # noqa: N815
    email: str | None = Field(default=None, max_length=320)


class PasswordChangeResource(BaseModel):
    currentPassword: str | None = Field(default=None, max_length=256)  # noqa: N815
    newPassword: str | None = Field(default=None, max_length=256)  # noqa: N815


class DeletionResource(BaseModel):
    """The publisher's email, typed again: a deletion this large is not one click."""

    confirmEmail: str | None = Field(default=None, max_length=320)  # noqa: N815
