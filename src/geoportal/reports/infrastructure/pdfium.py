"""Shared access to pdfium: page rendering and embedded files."""

from __future__ import annotations

import ctypes
import threading
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

#: pdfium is not thread safe: every use of the library goes through this lock.
LOCK = threading.Lock()

_MAX_ATTACHMENTS = 50


class AttachmentTooLarge(Exception):
    """The embedded file exceeds the limit; it was not read."""


def read_attachment(path: Path, name: str, limit_bytes: int) -> tuple[bytes, int] | None:
    """Content of the embedded file `name` and pages of the PDF; None if the PDF does not carry it.

    Raises `pdfium.PdfiumError` if the PDF cannot be opened."""
    with LOCK:
        document = pdfium.PdfDocument(str(path))
        try:
            for i in range(min(document.count_attachments(), _MAX_ATTACHMENTS)):
                attachment = document.get_attachment(i)
                if attachment.get_name() != name:
                    continue
                # The size is asked first: the declared one can lie, this one is the real one.
                size = ctypes.c_ulong()
                if not pdfium_c.FPDFAttachment_GetFile(attachment, None, 0, size):
                    return b"", len(document)
                if size.value > limit_bytes:
                    raise AttachmentTooLarge(f"{size.value} bytes")
                return bytes(attachment.get_data()), len(document)
            return None
        finally:
            document.close()
