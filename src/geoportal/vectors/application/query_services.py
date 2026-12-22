"""Queries of the vector layers: list of the project and its features as GeoJSON."""

from __future__ import annotations

from typing import Any

from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.shared.domain.value_objects import LayerSlug
from geoportal.vectors.domain.exceptions import VectorLayerNotFound
from geoportal.vectors.domain.model.aggregates import VectorLayer
from geoportal.vectors.domain.repositories import VectorLayerRepository


class VectorLayerQueryService:
    def __init__(self, projects: ProjectQueryService, repository: VectorLayerRepository) -> None:
        self._projects = projects
        self._repository = repository

    def of_project(self, project_id: int) -> list[VectorLayer]:
        self._projects.require(project_id)
        return self._repository.of_project(project_id)

    def palms_by_species(self, project_id: int) -> dict[str, int]:
        """Palms of a Telepalma KML by the name of their species; empty for any other KML."""
        return self._repository.attribute_counts(project_id, "especie")

    def feature_collection(self, project_id: int, slug: str) -> dict[str, Any]:
        """GeoJSON (RFC 7946: WGS84, longitude first) of a layer of THIS project."""
        self._projects.require(project_id)
        layer = self._repository.find(project_id, LayerSlug(slug))
        if layer is None or layer.id is None:
            raise VectorLayerNotFound(slug)
        b = layer.bounds
        return {"type": "FeatureCollection",
                "bbox": [b.min_lon, b.min_lat, b.max_lon, b.max_lat],
                "features": self._repository.features(layer.id)}
