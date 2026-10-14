"""Port to publish layers in the map server."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Protocol

from geoportal.shared.domain.value_objects import LayerName


class PublishFormat(Enum):
    """How the file is handed to GeoServer (REST segment and content type)."""

    GEOTIFF = ("file.geotiff", "image/tiff")
    WORLDIMAGE = ("file.worldimage", "application/zip")

    @property
    def rest_segment(self) -> str:
        return self.value[0]

    @property
    def content_type(self) -> str:
        return self.value[1]


class LayerPublisher(Protocol):
    def publish(self, name: LayerName, file: Path, format: PublishFormat) -> None:
        """Publishes and CHECKS that it ended up in the requested workspace; if
        not, withdraws it and raises."""

    def unpublish(self, name: LayerName) -> None:
        """Withdraws the layer. A layer that no longer exists is not an error."""
