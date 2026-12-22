"""Repositories of the identity context."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from geoportal.identity.domain.model.user import Role, User, UserSummary
from geoportal.shared.domain.viewer import Viewer


class UserRepository(Protocol):
    def find_by_id(self, user_id: str) -> User | None: ...

    def find_by_email(self, email: str) -> User | None: ...

    def find_admin(self) -> User | None: ...

    def all(self) -> list[UserSummary]: ...

    def add(self, first_names: str, last_names: str, email: str, password_hash: str,
            role: Role) -> User:
        """Raises EmailTaken if another account already uses the address."""

    def update_profile(self, user_id: str, first_names: str, last_names: str,
                       email: str) -> User:
        """Raises EmailTaken if another account already uses the address."""

    def set_password(self, user_id: str, password_hash: str, must_change: bool) -> None: ...

    def delete(self, user_id: str) -> bool: ...


class SessionRepository(Protocol):
    def add(self, token_hash: str, user_id: str, expires_at: datetime) -> None: ...

    def viewer(self, token_hash: str, now: datetime) -> Viewer | None:
        """The owner of a live session, or None if it expired or does not exist."""

    def delete(self, token_hash: str) -> None: ...

    def delete_for_user(self, user_id: str) -> int: ...

    def purge_expired(self, now: datetime) -> int: ...
