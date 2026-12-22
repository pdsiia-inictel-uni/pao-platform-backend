"""Assemblers from users to REST resources. The hash never leaves the server."""

from __future__ import annotations

from typing import Any

from geoportal.identity.domain.model.user import User, UserSummary


def user_resource(u: User) -> dict[str, Any]:
    return {"id": u.id, "firstNames": u.first_names, "lastNames": u.last_names,
            "email": u.email, "role": u.role.value,
            "mustChangePassword": u.must_change_password}


def user_summary_resource(s: UserSummary) -> dict[str, Any]:
    return {**user_resource(s.user), "projects": s.projects, "publishedProjects": s.published}
