"""PDF pages rendered as PNG (for the preview and the chat citations).

Images are delivered instead of the embedded PDF because the frontend CSP
forbids `frame-src` and `object-src`: a PDF viewer in an iframe would require
opening it. An image from the same origin fits in `img-src 'self'` untouched.

pypdfium2 already comes with pdfplumber. It is cached on disk next to the PDF.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pypdfium2 as pdfium

from geoportal.shared.domain.exceptions import ResourceNotFound

_SCALE = 1.5  # ~108 dpi: readable on screen without weighing more than ~200 KB per page
_MAX_PAGES = 500
_lock = threading.Lock()  # pdfium is not thread safe


def page_png(pdf: Path, number: int, cache: Path) -> Path:
    """`number` starts at 1, as in the document."""
    if number < 1 or number > _MAX_PAGES:
        raise ResourceNotFound("report.page-not-found")
    target = cache / f"{pdf.stem}.p{number}.png"
    if target.is_file():
        return target
    with _lock:
        document = pdfium.PdfDocument(str(pdf))
        try:
            if number > len(document):
                raise ResourceNotFound("report.page-not-found")
            page = document[number - 1]
            image = page.render(scale=_SCALE).to_pil()
            cache.mkdir(parents=True, exist_ok=True)
            image.save(target, format="PNG", optimize=True)
            page.close()
        finally:
            document.close()
    return target
