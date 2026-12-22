"""Commands: upload a vector KML to a project, and withdraw it."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO

from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import LayerSlug
from geoportal.vectors.application.outbound_services import KmlReader
from geoportal.vectors.domain.exceptions import VectorLayerAlreadyUploaded, VectorLayerNotFound
from geoportal.vectors.domain.model.aggregates import VectorLayer, new_vector_slug
from geoportal.vectors.domain.model.value_objects import GeometryFamily, title_from_filename
from geoportal.vectors.domain.repositories import VectorLayerRepository
from geoportal.vectors.domain.services import VectorPolicy

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class UploadedVector:
    original_name: str | None
    content: BinaryIO
    source_ip: str | None
    project_id: int


@dataclass(frozen=True)
class AcceptedVector:
    layer: VectorLayer
    warnings: list[Message]


class VectorLayerCommandService:
    def __init__(self, projects: ProjectQueryService, repository: VectorLayerRepository,
                 reader: KmlReader, policy: VectorPolicy,
                 clock: Callable[[], datetime]) -> None:
        self._projects = projects
        self._repository = repository
        self._reader = reader
        self._policy = policy
        self._clock = clock

    def upload(self, file: UploadedVector) -> AcceptedVector:
        self._projects.require(file.project_id)
        if self._repository.of_project(file.project_id):
            raise VectorLayerAlreadyUploaded()
        self._policy.require_quota(self._repository.count_by_source(file.source_ip))

        limits = self._policy.limits
        data = file.content.read(limits.max_size_bytes + 1)
        self._policy.require_kml(data)
        self._policy.require_admissible_size(len(data))

        content = self._reader.read(data, limits)
        warnings = self._policy.validate(content)
        assert content.bounds is not None  # guaranteed by the policy

        layer = self._repository.save(VectorLayer(
            id=None, slug=new_vector_slug(), project_id=file.project_id,
            title=title_from_filename(file.original_name),
            feature_count=len(content.features),
            point_count=content.count(GeometryFamily.POINT),
            line_count=content.count(GeometryFamily.LINE),
            polygon_count=content.count(GeometryFamily.POLYGON),
            bounds=content.bounds, file_sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data), source_ip=file.source_ip, created_at=self._clock(),
        ), content.features)
        log.info("Vector layer accepted: slug=%s project=%s features=%d vertices=%d "
                 "ignored=%s repaired=%d bytes=%d sha256=%s source=%s", layer.slug.value,
                 layer.project_id, layer.feature_count, content.vertices, dict(content.ignored),
                 content.repaired, layer.size_bytes, layer.file_sha256, file.source_ip)
        return AcceptedVector(layer, warnings)

    def delete(self, project_id: int, slug: str) -> None:
        self._projects.require(project_id)
        if not self._repository.delete(project_id, LayerSlug(slug)):
            raise VectorLayerNotFound(slug)
        log.info("Vector layer %s deleted from project %s", slug, project_id)
