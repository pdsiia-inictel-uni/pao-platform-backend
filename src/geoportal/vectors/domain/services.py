"""Admission policy of the vector layers."""

from __future__ import annotations

from dataclasses import dataclass

from geoportal.shared.domain.messages import Message
from geoportal.vectors.domain.exceptions import VectorQuotaExceeded, VectorRejected
from geoportal.vectors.domain.model.value_objects import VectorContent, VectorLimits, is_kml

_PERU = (-81.5, -68.5, -18.6, 0.2)  # lon_min, lon_max, lat_min, lat_max


@dataclass(frozen=True)
class VectorPolicy:
    """What is admitted and which warnings it deserves."""

    limits: VectorLimits

    @staticmethod
    def require_kml(data: bytes) -> None:
        """Recognized by its content; the name of the file does not decide."""
        if not data or is_kml(data):
            return
        if data.startswith(b"PK"):
            raise VectorRejected("kml.is-kmz")
        if data.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")):
            raise VectorRejected("kml.is-geotiff")
        raise VectorRejected("kml.unknown-format")

    def require_admissible_size(self, size_bytes: int) -> None:
        if size_bytes <= 0:
            raise VectorRejected("kml.empty")
        if size_bytes > self.limits.max_size_bytes:
            raise VectorRejected("kml.too-large", max_mb=self.limits.max_size_mb)

    def require_quota(self, published: int) -> None:
        if published >= self.limits.max_uploads_per_source:
            raise VectorQuotaExceeded(self.limits.max_uploads_per_source)

    def validate(self, content: VectorContent) -> list[Message]:
        if not content.features:
            raise VectorRejected(self._why_empty(content))
        if len(content.features) > self.limits.max_features:
            raise VectorRejected("kml.too-many-features", maximum=self.limits.max_features)
        if content.vertices > self.limits.max_vertices:
            raise VectorRejected("kml.too-many-vertices", maximum=self.limits.max_vertices)
        if content.bounds is None:
            raise VectorRejected("kml.no-features")
        return self._warnings(content)

    @staticmethod
    def _why_empty(content: VectorContent) -> str:
        ignored = content.ignored
        if ignored.get("Overlay"):
            return "kml.only-image-overlay"
        if ignored.get("NetworkLink"):
            return "kml.only-network-links"
        return "kml.no-features"

    @staticmethod
    def _warnings(content: VectorContent) -> list[Message]:
        warnings: list[Message] = []
        ignored = content.ignored
        for kind, code in (("NetworkLink", "kml.warning.ignored-network-links"),
                           ("Overlay", "kml.warning.ignored-overlays"),
                           ("Model", "kml.warning.ignored-models"),
                           ("Empty", "kml.warning.ignored-empty")):
            if ignored.get(kind):
                warnings.append(Message.of(code, count=ignored[kind]))
        if content.repaired:
            warnings.append(Message.of("kml.warning.repaired", count=content.repaired))
        if content.closed_rings:
            warnings.append(Message.of("kml.warning.rings-closed", count=content.closed_rings))
        if content.truncated_attributes:
            warnings.append(Message.of("kml.warning.attributes-truncated",
                                       count=content.truncated_attributes))
        b = content.bounds
        if b is not None and not b.intersects(*_PERU):
            warnings.append(Message.of("kml.warning.outside-peru"))
        return warnings
