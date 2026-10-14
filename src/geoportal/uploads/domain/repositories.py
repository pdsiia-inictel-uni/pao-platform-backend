"""Repositories of the uploads context."""

from __future__ import annotations

from typing import Protocol

from geoportal.shared.domain.value_objects import LayerSlug
from geoportal.uploads.domain.model.aggregates import Upload


class UploadRepository(Protocol):
    def save(self, upload: Upload) -> Upload: ...

    def find_by_slug(self, slug: LayerSlug) -> Upload | None: ...

    def delete(self, slug: LayerSlug) -> bool: ...

    def count_by_source(self, source_ip: str | None) -> int: ...
