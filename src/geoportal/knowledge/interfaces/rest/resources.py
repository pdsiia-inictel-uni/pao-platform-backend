"""Request resources of the chat API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class QuestionResource(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    sessionId: int | None = Field(default=None, ge=1)  # noqa: N815
