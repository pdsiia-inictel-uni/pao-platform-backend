"""Who is making the request, as the other bounded contexts need to know it."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Viewer:
    user_id: str
    is_admin: bool
    must_change_password: bool = False

    @property
    def ready(self) -> bool:
        return not self.must_change_password
