"""Entities of the curated catalog."""

from __future__ import annotations

from dataclasses import dataclass

from geoportal.shared.domain.exceptions import InvalidDomainValue

from .value_objects import Hectares


@dataclass(frozen=True)
class Plot:
    id: int | None
    code: str
    name: str | None
    area: Hectares

    def __post_init__(self) -> None:
        if not self.code or not self.code.strip():
            raise InvalidDomainValue("plot.code-required")
