"""Argon2id for passwords; random tokens for sessions and temporary passwords."""

from __future__ import annotations

import hashlib
import secrets

from argon2 import PasswordHasher as _Argon2
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_LETTERS = "abcdefghjkmnpqrstuvwxyz"
_DIGITS = "23456789"
_READABLE = _LETTERS + _DIGITS
TEMPORARY_LENGTH = 8


class Argon2PasswordHasher:
    """argon2-cffi defaults: Argon2id with the RFC 9106 low-memory profile."""

    def __init__(self) -> None:
        self._argon2 = _Argon2()

    def hash(self, password: str) -> str:
        return self._argon2.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._argon2.verify(password_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        try:
            return self._argon2.check_needs_rehash(password_hash)
        except InvalidHashError:
            return False


class TokenSecrets:
    def session_token(self) -> str:
        return secrets.token_urlsafe(32)

    def token_hash(self, token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def temporary_password(self) -> str:
        """Eight characters, letters and digits, e.g. «k7mp4qrt» (~40 bits)."""
        while True:
            candidate = "".join(secrets.choice(_READABLE) for _ in range(TEMPORARY_LENGTH))
            if any(c in _DIGITS for c in candidate) and any(c in _LETTERS for c in candidate):
                return candidate
