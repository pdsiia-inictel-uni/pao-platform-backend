"""Exceptions of the identity context."""

from __future__ import annotations

from geoportal.shared.domain.exceptions import (
    Conflict,
    Forbidden,
    InvalidRequest,
    QuotaExceeded,
    ResourceNotFound,
    Unauthenticated,
)


class InvalidCredentials(Unauthenticated):

    def __init__(self) -> None:
        super().__init__("auth.invalid-credentials")


class SignInRequired(Unauthenticated):
    def __init__(self) -> None:
        super().__init__("auth.required")


class PasswordChangeRequired(Forbidden):
    def __init__(self) -> None:
        super().__init__("auth.password-change-required")


class AdministratorOnly(Forbidden):
    def __init__(self) -> None:
        super().__init__("auth.admin-only")


class TooManyAttempts(QuotaExceeded):
    def __init__(self, minutes: int) -> None:
        super().__init__("auth.too-many-attempts", minutes=minutes)


class UserNotFound(ResourceNotFound):
    def __init__(self) -> None:
        super().__init__("user.not-found")


class EmailTaken(Conflict):
    def __init__(self, email: str) -> None:
        super().__init__("user.email-taken", email=email)


class AdministratorProtected(Forbidden):
    """The administrator must always exist: nobody deletes or resets it here."""

    def __init__(self) -> None:
        super().__init__("user.admin-protected")


class WrongCurrentPassword(InvalidRequest):
    def __init__(self) -> None:
        super().__init__("user.current-password-wrong")


class DeletionNotConfirmed(InvalidRequest):
    def __init__(self) -> None:
        super().__init__("user.delete-confirmation")


class PasswordUnchanged(InvalidRequest):
    def __init__(self) -> None:
        super().__init__("user.password-unchanged")
