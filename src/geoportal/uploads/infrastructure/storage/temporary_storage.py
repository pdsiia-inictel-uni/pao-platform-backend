"""TEMPORARY storage of the uploaded layers.

The backend does not keep the layers: the only store of a KMZ or a GeoTIFF is
GeoServer, which keeps its own copy when it receives it. Here the file only
lives as long as the upload —validating it, reading its header, converting the
KMZ and publishing it— in a temporary folder of the operating system (%TEMP% or
/tmp), deleted at the end whether the publication worked or not.

The name on disk is the generated slug, never the name the client sent.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import tempfile
import threading
from pathlib import Path
from typing import BinaryIO

from geoportal.shared.domain.value_objects import LayerSlug
from geoportal.uploads.application.outbound_services import StoredFile
from geoportal.uploads.domain.exceptions import UploadRejected
from geoportal.uploads.domain.model.value_objects import HEADER_BYTES, recognize_format

log = logging.getLogger(__name__)

_BLOCK = 64 * 1024


class TemporaryUploadStorage:
    """Implements `UploadStorage` with one temporary folder per upload."""

    def __init__(self) -> None:
        self._folders: dict[str, Path] = {}
        self._lock = threading.Lock()

    def save(self, slug: LayerSlug, content: BinaryIO, limit_bytes: int) -> StoredFile:
        folder = Path(tempfile.mkdtemp(prefix=f"geoportal-{slug.value}-"))
        with self._lock:
            self._folders[slug.value] = folder
        partial = folder / f"{slug.value}.partial"
        digest = hashlib.sha256()
        total = 0
        format = None
        with partial.open("wb") as output:
            while block := content.read(_BLOCK):
                if format is None:
                    if len(block) < HEADER_BYTES:
                        raise UploadRejected("upload.truncated")
                    format = recognize_format(block[:HEADER_BYTES])
                total += len(block)
                if total > limit_bytes:
                    raise UploadRejected("upload.too-large", max_mb=limit_bytes // (1024 * 1024))
                digest.update(block)
                output.write(block)
        if total == 0 or format is None:
            raise UploadRejected("upload.empty")
        target = folder / f"{slug.value}{format.file_extension}"
        partial.replace(target)
        return StoredFile(target, format, digest.hexdigest(), total)

    def delete(self, slug: LayerSlug) -> None:
        """Deletes the temporary folder of the upload. Idempotent."""
        with self._lock:
            folder = self._folders.pop(slug.value, None)
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
