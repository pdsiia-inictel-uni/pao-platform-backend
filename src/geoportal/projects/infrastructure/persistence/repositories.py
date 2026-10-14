"""Persistence of projects."""

from __future__ import annotations

from geoportal.projects.domain.model.aggregates import Project, ProjectWithSummary
from geoportal.shared.infrastructure.database import Connections


class SqlProjectRepository:
    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def find_all(self) -> list[ProjectWithSummary]:
        with self._connection() as conn:
            rows = conn.execute("""
                SELECT p.id, p.slug, p.name, p.description, p.created_at,
                       (SELECT count(*) FROM flights f WHERE f.project_id = p.id) AS flights,
                       (SELECT count(*) FROM rag.reports r
                         WHERE r.project_id = p.id AND r.status = 'READY') AS with_report,
                       (SELECT count(*) FROM uploads u WHERE u.project_id = p.id) AS layers
                  FROM projects p
                 ORDER BY p.created_at DESC
            """).fetchall()
        return [ProjectWithSummary(_to_domain(r), r["flights"], r["with_report"], r["layers"])
                for r in rows]

    def find_by_id(self, project_id: int) -> Project | None:
        with self._connection() as conn:
            row = conn.execute("SELECT id, slug, name, description, created_at FROM projects "
                               "WHERE id = %s", (project_id,)).fetchone()
        return _to_domain(row) if row else None

    def exists_by_slug(self, slug: str) -> bool:
        with self._connection() as conn:
            return conn.execute("SELECT 1 FROM projects WHERE slug = %s", (slug,)).fetchone() is not None

    def save(self, project: Project, slug: str) -> Project:
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO projects (slug, name, description) VALUES (%s, %s, %s) "
                "RETURNING id, slug, name, description, created_at",
                (slug, project.name, project.description)).fetchone()
        return _to_domain(row)

    def contents(self, project_id: int) -> dict[str, int]:
        with self._connection() as conn:
            return conn.execute("""
                SELECT (SELECT count(*) FROM flights WHERE project_id = %(p)s) AS flights,
                       (SELECT count(*) FROM rag.reports WHERE project_id = %(p)s) AS reports,
                       (SELECT count(*) FROM rag.fragments WHERE project_id = %(p)s) AS fragments,
                       (SELECT count(*) FROM rag.chat_messages m
                          JOIN rag.chat_sessions s ON s.id = m.session_id
                         WHERE s.project_id = %(p)s) AS messages
            """, {"p": project_id}).fetchone()

    def delete(self, project_id: int) -> bool:
        """Deletes in cascade flights, reports, extracted data and fragments.
        Layers are left with project_id NULL: withdrawing them from GeoServer is
        done by the command service BEFORE getting here."""
        with self._connection() as conn:
            return conn.execute("DELETE FROM projects WHERE id = %s", (project_id,)).rowcount > 0


def _to_domain(r: dict) -> Project:
    return Project(r["id"], r["slug"], r["name"], r["description"], r["created_at"])
