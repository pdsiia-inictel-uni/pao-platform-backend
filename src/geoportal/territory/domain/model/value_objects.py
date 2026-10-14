"""Administrative location (departments and provinces of Peru)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class AdministrativeLocation:
    departments: list[str] = field(default_factory=list)
    provinces: list[str] = field(default_factory=list)

    @property
    def is_known(self) -> bool:
        return bool(self.departments)
