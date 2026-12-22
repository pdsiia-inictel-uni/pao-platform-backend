"""VectorLayer: a KML of a project, and its identity."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime

from geoportal.shared.domain.value_objects import LayerSlug

from .value_objects import Bounds

VECTOR_PREFIX = "vector-"
_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_RANDOM_LENGTH = 26


def new_vector_slug() -> LayerSlug:
    return LayerSlug(VECTOR_PREFIX + "".join(secrets.choice(_ALPHABET)
                                             for _ in range(_RANDOM_LENGTH)))


@dataclass(frozen=True)
class VectorLayer:
    id: int | None
    slug: LayerSlug
    project_id: int
    title: str
    feature_count: int
    point_count: int
    line_count: int
    polygon_count: int
    bounds: Bounds
    file_sha256: str
    size_bytes: int
    source_ip: str | None
    created_at: datetime
