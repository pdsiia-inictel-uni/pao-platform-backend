"""Ports of the vector layers context."""

from __future__ import annotations

from typing import Protocol

from geoportal.vectors.domain.model.value_objects import VectorContent, VectorLimits


class KmlReader(Protocol):
    def read(self, content: bytes, limits: VectorLimits) -> VectorContent:
        """Reads the KML WITHOUT downloading anything it references, applying the limits while reading."""
