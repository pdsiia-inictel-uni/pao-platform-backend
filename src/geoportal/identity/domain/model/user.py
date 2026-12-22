"""User: someone who may publish in the geoportal."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum

from geoportal.shared.domain.exceptions import InvalidDomainValue
from geoportal.shared.domain.viewer import Viewer

MAX_NAME_LENGTH = 100
MAX_EMAIL_LENGTH = 254
MIN_PASSWORD_LENGTH = 6
#: Argon2 hashes any length, but a 1 MB «password» is a way to burn CPU.
MAX_PASSWORD_LENGTH = 128

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
# The passwords anyone tries first.
_COMMON = {"123456", "1234567", "12345678", "123456789", "1234567890", "0123456789",
           "654321", "123123", "123321", "112233", "121212", "111222", "abc123", "abcdef",
           "qwerty", "qwerty123", "qwertyuiop", "asdfgh", "zxcvbn", "iloveyou", "monkey",
           "dragon", "password", "password1", "password12", "password123", "passw0rd",
           "contraseña", "contrasena", "contrasena1", "clave123", "admin123", "administrador",
           "geoportal", "geoportal1", "aguajal", "aguajales", "aguajales1", "inictel", "inictel1"}


class Role(str, Enum):
    ADMIN = "ADMIN"
    PUBLISHER = "PUBLISHER"


@dataclass(frozen=True)
class User:
    id: str
    first_names: str
    last_names: str
    email: str
    password_hash: str
    role: Role
    must_change_password: bool

    @property
    def is_admin(self) -> bool:
        return self.role is Role.ADMIN

    def viewer(self) -> Viewer:
        return Viewer(self.id, self.is_admin, self.must_change_password)


@dataclass(frozen=True)
class UserSummary:
    """A row of the administrator's list: the user and how much they own."""

    user: User
    projects: int
    published: int


def person_name(value: str | None, field: str) -> str:
    """Names as people write them: spaces collapsed, no control characters."""
    text = " ".join((value or "").split())
    if not text:
        raise InvalidDomainValue(f"user.{field}-required")
    if len(text) > MAX_NAME_LENGTH:
        raise InvalidDomainValue(f"user.{field}-too-long", maximum=MAX_NAME_LENGTH)
    if any(unicodedata.category(c).startswith("C") for c in text):
        raise InvalidDomainValue(f"user.{field}-invalid")
    return text


def email_address(value: str | None) -> str:
    """Lower case and trimmed: «Ana@INICTEL.edu.pe» and «ana@inictel.edu.pe» are the same account."""
    text = (value or "").strip().lower()
    if not text:
        raise InvalidDomainValue("user.email-required")
    if len(text) > MAX_EMAIL_LENGTH or not _EMAIL.match(text):
        raise InvalidDomainValue("user.email-invalid")
    return text


def check_new_password(password: str | None, email: str) -> str:
    password = password or ""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise InvalidDomainValue("user.password-too-short", minimum=MIN_PASSWORD_LENGTH)
    if len(password) > MAX_PASSWORD_LENGTH:
        raise InvalidDomainValue("user.password-too-long", maximum=MAX_PASSWORD_LENGTH)
    lowered = password.lower()
    if lowered in _COMMON or len(set(password)) < 4 or lowered == email \
            or lowered == email.split("@")[0]:
        raise InvalidDomainValue("user.password-too-common")
    return password
