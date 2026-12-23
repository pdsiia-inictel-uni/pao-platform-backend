"""Use cases of the identity context: sign in, own account, administration."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from geoportal.identity.application.login_throttle import LoginThrottle
from geoportal.identity.application.ports import PasswordHasher, Secrets
from geoportal.identity.domain.exceptions import (
    AdministratorProtected,
    DeletionNotConfirmed,
    InvalidCredentials,
    PasswordUnchanged,
    TooManyAttempts,
    UserNotFound,
    WrongCurrentPassword,
)
from geoportal.identity.domain.model.user import (
    Role,
    User,
    UserSummary,
    check_new_password,
    email_address,
    person_name,
)
from geoportal.identity.domain.repositories import SessionRepository, UserRepository
from geoportal.shared.domain.viewer import Viewer

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SignedIn:
    user: User
    token: str
    expires_at: datetime


class AuthenticationService:
    """Sessions: opaque random tokens, of which only the hash is stored."""

    def __init__(self, users: UserRepository, sessions: SessionRepository,
                 hasher: PasswordHasher, secrets: Secrets, throttle: LoginThrottle,
                 clock: Callable[[], datetime], session_hours: int) -> None:
        self._users = users
        self._sessions = sessions
        self._hasher = hasher
        self._secrets = secrets
        self._throttle = throttle
        self._clock = clock
        self._lifetime = timedelta(hours=session_hours)
        self._decoy = hasher.hash("decoy password that matches nothing")

    @property
    def session_seconds(self) -> int:
        return int(self._lifetime.total_seconds())

    def sign_in(self, email: str | None, password: str | None, client: str) -> SignedIn:
        address = (email or "").strip().lower()
        key = f"{client}|{address}"
        if self._throttle.blocked(key):
            raise TooManyAttempts(self._throttle.minutes)
        user = self._users.find_by_email(address) if address else None
        valid = self._hasher.verify(user.password_hash if user else self._decoy, password or "")
        if user is None or not valid:
            self._throttle.failed(key)
            log.warning("Failed sign-in for «%s» from %s", address[:254], client)
            raise InvalidCredentials()
        self._throttle.succeeded(key)
        if self._hasher.needs_rehash(user.password_hash):
            self._users.set_password(user.id, self._hasher.hash(password or ""),
                                     user.must_change_password)
        log.info("User %s signed in from %s", user.id, client)
        return self._open_session(user)

    def _open_session(self, user: User) -> SignedIn:
        token = self._secrets.session_token()
        expires = self._clock() + self._lifetime
        self._sessions.add(self._secrets.token_hash(token), user.id, expires)
        return SignedIn(user, token, expires)

    def viewer(self, token: str | None) -> Viewer | None:
        if not token or len(token) > 200:
            return None
        return self._sessions.viewer(self._secrets.token_hash(token), self._clock())

    def sign_out(self, token: str | None) -> None:
        if token:
            self._sessions.delete(self._secrets.token_hash(token))

    def purge_expired(self) -> int:
        return self._sessions.purge_expired(self._clock())

    def me(self, user_id: str) -> User:
        user = self._users.find_by_id(user_id)
        if user is None:
            raise UserNotFound()
        return user

    def update_profile(self, user_id: str, first_names: str | None, last_names: str | None,
                       email: str | None) -> User:
        self.me(user_id)
        return self._users.update_profile(user_id, person_name(first_names, "first-names"),
                                          person_name(last_names, "last-names"),
                                          email_address(email))

    def change_password(self, user_id: str, current: str | None, new: str | None) -> SignedIn:
        user = self.me(user_id)
        key = f"password|{user_id}"
        if self._throttle.blocked(key):
            raise TooManyAttempts(self._throttle.minutes)
        if not self._hasher.verify(user.password_hash, current or ""):
            self._throttle.failed(key)
            raise WrongCurrentPassword()
        self._throttle.succeeded(key)
        password = check_new_password(new, user.email)
        if password == current:
            raise PasswordUnchanged()
        self._users.set_password(user.id, self._hasher.hash(password), must_change=False)
        self._sessions.delete_for_user(user.id)
        log.info("User %s changed their password", user.id)
        return self._open_session(self.me(user_id))


@dataclass(frozen=True)
class WithTemporaryPassword:
    user: User
    temporary_password: str


class UserAdministrationService:
    """What only the administrator does: publishers' accounts."""

    def __init__(self, users: UserRepository, sessions: SessionRepository,
                 hasher: PasswordHasher, secrets: Secrets,
                 projects_of: Callable[[str], list[int]],
                 delete_project: Callable[[int], Any]) -> None:
        self._users = users
        self._sessions = sessions
        self._hasher = hasher
        self._secrets = secrets
        self._projects_of = projects_of
        self._delete_project = delete_project

    def all(self) -> list[UserSummary]:
        return self._users.all()

    def create_publisher(self, first_names: str | None, last_names: str | None,
                         email: str | None) -> WithTemporaryPassword:
        temporary = self._secrets.temporary_password()
        user = self._users.add(person_name(first_names, "first-names"),
                               person_name(last_names, "last-names"), email_address(email),
                               self._hasher.hash(temporary), Role.PUBLISHER)
        log.info("Publisher %s created", user.id)
        return WithTemporaryPassword(user, temporary)

    def _publisher(self, user_id: str) -> User:
        user = self._users.find_by_id(user_id)
        if user is None:
            raise UserNotFound()
        if user.is_admin:
            raise AdministratorProtected()
        return user

    def reset_password(self, user_id: str) -> WithTemporaryPassword:
        user = self._publisher(user_id)
        temporary = self._secrets.temporary_password()
        self._users.set_password(user.id, self._hasher.hash(temporary), must_change=True)
        self._sessions.delete_for_user(user.id)
        log.info("Password of publisher %s reset by the administrator", user.id)
        return WithTemporaryPassword(self._publisher(user_id), temporary)

    def delete_publisher(self, user_id: str, confirmation: str | None) -> dict[str, int]:
        """Deletes the publisher and EVERY project they own, completely."""
        user = self._publisher(user_id)
        if (confirmation or "").strip().lower() != user.email:
            raise DeletionNotConfirmed()
        projects = self._projects_of(user.id)
        for project_id in projects:
            self._delete_project(project_id)
        self._users.delete(user.id)
        log.info("Publisher %s deleted with %d project(s)", user.id, len(projects))
        return {"projects": len(projects)}


class AdministratorBootstrap:
    """On every start: the administrator exists, and owns the orphan projects."""

    def __init__(self, users: UserRepository, hasher: PasswordHasher,
                 adopt_orphans: Callable[[str], int]) -> None:
        self._users = users
        self._hasher = hasher
        self._adopt_orphans = adopt_orphans

    def ensure(self, first_names: str, last_names: str, email: str | None,
               password: str | None) -> User:
        admin = self._users.find_admin()
        if admin is None:
            if not email or not password:
                raise RuntimeError("There is no administrator yet: set APP_ADMIN_EMAIL and "
                                   "APP_ADMIN_PASSWORD so it can be created on this start")
            address = email_address(email)
            admin = self._users.add(person_name(first_names, "first-names"),
                                    person_name(last_names, "last-names"), address,
                                    self._hasher.hash(check_new_password(password, address)),
                                    Role.ADMIN)
            log.warning("Administrator %s created; it must change its password on first "
                        "sign-in", address)
        adopted = self._adopt_orphans(admin.id)
        if adopted:
            log.info("%d project(s) without owner assigned to the administrator", adopted)
        return admin
