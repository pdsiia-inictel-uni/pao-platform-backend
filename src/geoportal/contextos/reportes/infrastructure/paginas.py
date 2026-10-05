"""Páginas de un PDF renderizadas como PNG (para la vista previa y las citas del chat).

Se entregan imágenes y no el PDF incrustado porque la CSP del frontend prohíbe
`frame-src` y `object-src`: un visor de PDF en un iframe exigiría abrirla. Una
imagen del propio origen cabe en `img-src 'self'` sin tocar nada.

pypdfium2 ya viene con pdfplumber. Se cachea en disco junto al PDF.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pypdfium2 as pdfium

from geoportal.compartido.domain.excepciones import RecursoNoEncontrado

_ESCALA = 1.5  # ~108 ppp: legible en pantalla sin pesar más de ~200 KB por página
_MAXIMO_DE_PAGINAS = 500
_cerrojo = threading.Lock()  # pdfium no es seguro entre hilos


def numero_de_paginas(pdf: Path) -> int:
    with _cerrojo:
        documento = pdfium.PdfDocument(str(pdf))
        try:
            return len(documento)
        finally:
            documento.close()


def pagina_png(pdf: Path, numero: int, cache: Path) -> Path:
    """`numero` empieza en 1, como en el documento."""
    if numero < 1 or numero > _MAXIMO_DE_PAGINAS:
        raise RecursoNoEncontrado("La página solicitada no existe.")
    destino = cache / f"{pdf.stem}.p{numero}.png"
    if destino.is_file():
        return destino
    with _cerrojo:
        documento = pdfium.PdfDocument(str(pdf))
        try:
            if numero > len(documento):
                raise RecursoNoEncontrado("La página solicitada no existe.")
            pagina = documento[numero - 1]
            imagen = pagina.render(scale=_ESCALA).to_pil()
            cache.mkdir(parents=True, exist_ok=True)
            imagen.save(destino, format="PNG", optimize=True)
            pagina.close()
        finally:
            documento.close()
    return destino
