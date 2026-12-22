"""Ports of the identity context: what the application needs from outside."""

from __future__ import annotations

from typing import Protocol


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...

    def verify(self, password_hash: str, password: str) -> bool: ...

    def needs_rehash(self, password_hash: str) -> bool: ...


class Secrets(Protocol):
    def session_token(self) -> str:
        """A new random session token (what travels in the cookie)."""

    def token_hash(self, token: str) -> str:
        """What is stored of it: knowing the hash does not open the session."""

    def temporary_password(self) -> str: ...
