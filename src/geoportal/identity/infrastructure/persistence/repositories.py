"""Persistence of users and sessions."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from psycopg import errors

from geoportal.identity.domain.exceptions import EmailTaken
from geoportal.identity.domain.model.user import Role, User, UserSummary
from geoportal.shared.domain.viewer import Viewer
from geoportal.shared.infrastructure.database import Connections

_COLUMNS = "id::text AS id, first_names, last_names, email, password_hash, role, " \
           "must_change_password"


def _user(r: dict) -> User:
    return User(r["id"], r["first_names"], r["last_names"], r["email"], r["password_hash"],
                Role(r["role"]), r["must_change_password"])


class SqlUserRepository:
    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def _one(self, where: str, *params) -> User | None:
        with self._connection() as conn:
            row = conn.execute(f"SELECT {_COLUMNS} FROM users WHERE {where}", params).fetchone()
        return _user(row) if row else None

    def find_by_id(self, user_id: str) -> User | None:
        try:
            UUID(user_id)
        except (ValueError, TypeError):
            return None
        return self._one("id = %s::uuid", user_id)

    def find_by_email(self, email: str) -> User | None:
        return self._one("email = %s", email)

    def find_admin(self) -> User | None:
        return self._one("role = 'ADMIN'")

    def all(self) -> list[UserSummary]:
        with self._connection() as conn:
            rows = conn.execute(f"""
                SELECT {", ".join("u." + c.strip() for c in _COLUMNS.split(","))},
                       count(p.id) AS projects,
                       count(p.id) FILTER (WHERE p.status = 'PUBLISHED') AS published
                  FROM users u LEFT JOIN projects p ON p.owner_id = u.id
                 GROUP BY u.id
                 ORDER BY u.role, lower(u.last_names), lower(u.first_names)
            """).fetchall()
        return [UserSummary(_user(r), r["projects"], r["published"]) for r in rows]

    def add(self, first_names: str, last_names: str, email: str, password_hash: str,
            role: Role) -> User:
        try:
            with self._connection() as conn:
                row = conn.execute(
                    f"INSERT INTO users (first_names, last_names, email, password_hash, role, "
                    f"must_change_password) VALUES (%s, %s, %s, %s, %s, TRUE) "
                    f"RETURNING {_COLUMNS}",
                    (first_names, last_names, email, password_hash, role.value)).fetchone()
        except errors.UniqueViolation as exc:
            raise EmailTaken(email) from exc
        return _user(row)

    def update_profile(self, user_id: str, first_names: str, last_names: str,
                       email: str) -> User:
        try:
            with self._connection() as conn:
                row = conn.execute(
                    f"UPDATE users SET first_names = %s, last_names = %s, email = %s "
                    f"WHERE id = %s::uuid RETURNING {_COLUMNS}",
                    (first_names, last_names, email, user_id)).fetchone()
        except errors.UniqueViolation as exc:
            raise EmailTaken(email) from exc
        return _user(row)

    def set_password(self, user_id: str, password_hash: str, must_change: bool) -> None:
        with self._connection() as conn:
            conn.execute("UPDATE users SET password_hash = %s, must_change_password = %s "
                         "WHERE id = %s::uuid", (password_hash, must_change, user_id))

    def delete(self, user_id: str) -> bool:
        with self._connection() as conn:
            return conn.execute("DELETE FROM users WHERE id = %s::uuid AND role = 'PUBLISHER'",
                                (user_id,)).rowcount > 0


class SqlSessionRepository:
    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def add(self, token_hash: str, user_id: str, expires_at: datetime) -> None:
        with self._connection() as conn:
            conn.execute("INSERT INTO user_sessions (token_hash, user_id, expires_at) "
                         "VALUES (%s, %s::uuid, %s)", (token_hash, user_id, expires_at))

    def viewer(self, token_hash: str, now: datetime) -> Viewer | None:
        with self._connection() as conn:
            row = conn.execute("""
                SELECT u.id::text AS id, u.role, u.must_change_password
                  FROM user_sessions s JOIN users u ON u.id = s.user_id
                 WHERE s.token_hash = %s AND s.expires_at > %s
            """, (token_hash, now)).fetchone()
        return Viewer(row["id"], row["role"] == Role.ADMIN.value,
                      row["must_change_password"]) if row else None

    def delete(self, token_hash: str) -> None:
        with self._connection() as conn:
            conn.execute("DELETE FROM user_sessions WHERE token_hash = %s", (token_hash,))

    def delete_for_user(self, user_id: str) -> int:
        with self._connection() as conn:
            return conn.execute("DELETE FROM user_sessions WHERE user_id = %s::uuid",
                                (user_id,)).rowcount

    def purge_expired(self, now: datetime) -> int:
        with self._connection() as conn:
            return conn.execute("DELETE FROM user_sessions WHERE expires_at <= %s",
                                (now,)).rowcount
