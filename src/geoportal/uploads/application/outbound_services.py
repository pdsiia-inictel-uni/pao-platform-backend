"""Ports of the uploads context."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Protocol

from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import LayerSlug
from geoportal.uploads.domain.model.value_objects import GeoTiffMetadata, UploadFormat


@dataclass(frozen=True)
class StoredFile:
    path: Path
    format: UploadFormat
    sha256: str
    size_bytes: int


class UploadStorage(Protocol):
    """TEMPORARY storage: the file only exists while the upload lasts. The
    published layer lives only in GeoServer."""

    def save(self, slug: LayerSlug, content: BinaryIO, limit_bytes: int) -> StoredFile:
        """Copies while checking the signature and the REAL size."""

    def delete(self, slug: LayerSlug) -> None:
        """Deletes the temporary copy. It is ALWAYS called when the upload ends."""


class GeoTiffInspector(Protocol):
    def inspect(self, file: Path) -> GeoTiffMetadata: ...


@dataclass
class ConvertedRaster:
    """Result of converting a KMZ: the package to publish and what is known of it.

    `close()` deletes the temporary directory; it must always be called.
    """

    file: Path
    metadata: GeoTiffMetadata
    warnings: list[Message] = field(default_factory=list)
    _temporary: Path | None = None
    _delete: Callable[[Path], None] | None = None

    def close(self) -> None:
        if self._delete is not None and self._temporary is not None:
            self._delete(self._temporary)


class KmzConverter(Protocol):
    def convert(self, kmz: Path, slug: LayerSlug) -> ConvertedRaster: ...
