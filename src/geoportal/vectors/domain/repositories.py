"""Repositories of the vector layers context."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from geoportal.shared.domain.value_objects import LayerSlug
from geoportal.vectors.domain.model.aggregates import VectorLayer
from geoportal.vectors.domain.model.value_objects import VectorFeature


class VectorLayerRepository(Protocol):
    def save(self, layer: VectorLayer, features: Sequence[VectorFeature]) -> VectorLayer:
        """The layer and ALL its features, in a single transaction.

        Raises `VectorLayerAlreadyUploaded` if the project already has one."""

    def of_project(self, project_id: int) -> list[VectorLayer]: ...

    def find(self, project_id: int, slug: LayerSlug) -> VectorLayer | None:
        """Only within the project: a layer of another project is not found."""

    def features(self, layer_id: int) -> list[dict[str, Any]]:
        """GeoJSON features, in the order of the file."""

    def attribute_counts(self, project_id: int, attribute: str) -> dict[str, int]:
        """How many features of the project have each value of an attribute."""

    def delete(self, project_id: int, slug: LayerSlug) -> bool: ...

    def count_by_source(self, source_ip: str | None) -> int: ...
