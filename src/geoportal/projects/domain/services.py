"""Domain services of the projects context."""

from __future__ import annotations

import re
import unicodedata


def slug_from(name: str) -> str:
    """«Aguajales de Parinari 2025» → «aguajales-de-parinari-2025».

    The user does not type two fields for the same thing: the slug is derived
    from the name with the same rule the database enforces. If nothing usable is
    left, a generic prefix is used instead of failing.
    """
    without_marks = "".join(c for c in unicodedata.normalize("NFD", name)
                            if unicodedata.category(c) != "Mn")
    base = re.sub(r"[^a-z0-9]+", "-", without_marks.lower()).strip("-")
    if len(base) < 3:
        base = "project-" + base
    base = base.strip("-") if len(base) <= 60 else base[:60].rstrip("-")
    return base
