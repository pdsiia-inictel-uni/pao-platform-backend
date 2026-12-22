"""Persistence of projects."""

from __future__ import annotations

from geoportal.projects.domain.model.aggregates import (
    Project,
    ProjectStatus,
    ProjectWithSummary,
)
from geoportal.shared.domain.viewer import Viewer
from geoportal.shared.infrastructure.database import Connections

#: The project with its owner's name, for every read.
_SELECT = """
    SELECT p.id, p.slug, p.name, p.description, p.created_at, p.owner_id::text AS owner_id,
           p.status, p.published_at,
           CASE WHEN u.id IS NULL THEN NULL
                ELSE u.first_names || ' ' || u.last_names END AS owner_name
"""
_FROM = " FROM projects p LEFT JOIN users u ON u.id = p.owner_id "


class SqlProjectRepository:
    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def find_all(self, viewer: Viewer | None) -> list[ProjectWithSummary]:
        # The same rule as can_view(), in SQL: published, or editable by the viewer.
        if viewer is not None and viewer.ready and viewer.is_admin:
            visible, params = "TRUE", {}
        elif viewer is not None and viewer.ready:
            visible, params = "(p.status = 'PUBLISHED' OR p.owner_id = %(viewer)s::uuid)", \
                {"viewer": viewer.user_id}
        else:
            visible, params = "p.status = 'PUBLISHED'", {}
        with self._connection() as conn:
            rows = conn.execute(_SELECT + """,
                       (SELECT count(*) FROM flights f WHERE f.project_id = p.id) AS flights,
                       (SELECT count(*) FROM rag.reports r
                         WHERE r.project_id = p.id AND r.status = 'READY') AS with_report,
                       (SELECT count(*) FROM uploads up WHERE up.project_id = p.id) AS layers,
                       (SELECT count(*) FROM vector_layers v
                         WHERE v.project_id = p.id) AS vector_layers
            """ + _FROM + f" WHERE {visible} ORDER BY p.created_at DESC", params).fetchall()
        return [ProjectWithSummary(_to_domain(r), r["flights"], r["with_report"], r["layers"],
                                   r["vector_layers"])
                for r in rows]

    def find_by_id(self, project_id: int) -> Project | None:
        with self._connection() as conn:
            row = conn.execute(_SELECT + _FROM + "WHERE p.id = %s", (project_id,)).fetchone()
        return _to_domain(row) if row else None

    def exists_by_slug(self, slug: str) -> bool:
        with self._connection() as conn:
            return conn.execute("SELECT 1 FROM projects WHERE slug = %s", (slug,)).fetchone() is not None

    def save(self, project: Project, slug: str, owner_id: str) -> Project:
        with self._connection() as conn:
            row = conn.execute(
                "INSERT INTO projects (slug, name, description, owner_id) "
                "VALUES (%s, %s, %s, %s::uuid) RETURNING id",
                (slug, project.name, project.description, owner_id)).fetchone()
        return self.find_by_id(row["id"])  # type: ignore[return-value]

    def update(self, project_id: int, name: str, description: str | None) -> Project:
        with self._connection() as conn:
            conn.execute("UPDATE projects SET name = %s, description = %s WHERE id = %s",
                         (name, description, project_id))
        return self.find_by_id(project_id)  # type: ignore[return-value]

    def set_status(self, project_id: int, status: ProjectStatus) -> Project:
        # Publishing again keeps the first publication date.
        with self._connection() as conn:
            conn.execute("""
                UPDATE projects
                   SET status = %(s)s::varchar,
                       published_at = CASE WHEN %(s)s::varchar = 'PUBLISHED'
                                           THEN coalesce(published_at, NOW()) END
                 WHERE id = %(p)s
            """, {"s": status.value, "p": project_id})
        return self.find_by_id(project_id)  # type: ignore[return-value]

    def ids_owned_by(self, owner_id: str) -> list[int]:
        with self._connection() as conn:
            rows = conn.execute("SELECT id FROM projects WHERE owner_id = %s::uuid ORDER BY id",
                                (owner_id,)).fetchall()
        return [r["id"] for r in rows]

    def adopt_orphans(self, owner_id: str) -> int:
        with self._connection() as conn:
            return conn.execute("UPDATE projects SET owner_id = %s::uuid WHERE owner_id IS NULL",
                                (owner_id,)).rowcount

    def contents(self, project_id: int) -> dict[str, int]:
        with self._connection() as conn:
            return conn.execute("""
                SELECT (SELECT count(*) FROM flights WHERE project_id = %(p)s) AS flights,
                       (SELECT count(*) FROM rag.reports WHERE project_id = %(p)s) AS reports,
                       (SELECT count(*) FROM rag.fragments WHERE project_id = %(p)s) AS fragments,
                       (SELECT count(*) FROM vector_layers
                         WHERE project_id = %(p)s) AS vector_layers,
                       (SELECT count(*) FROM rag.chat_messages m
                          JOIN rag.chat_sessions s ON s.id = m.session_id
                         WHERE s.project_id = %(p)s) AS messages
            """, {"p": project_id}).fetchone()

    def delete(self, project_id: int) -> bool:
        with self._connection() as conn:
            return conn.execute("DELETE FROM projects WHERE id = %s", (project_id,)).rowcount > 0


def _to_domain(r: dict) -> Project:
    return Project(r["id"], r["slug"], r["name"], r["description"], r["created_at"],
                   r["owner_id"], r["owner_name"], ProjectStatus(r["status"]), r["published_at"])
