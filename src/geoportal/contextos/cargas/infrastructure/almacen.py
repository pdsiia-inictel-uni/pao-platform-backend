"""Almacén TEMPORAL de las capas subidas.

El backend no conserva las capas: el único almacén de un KMZ o un GeoTIFF es
GeoServer, que guarda su propia copia al recibirlo. Aquí el archivo solo vive
lo que dura la subida —validarlo, leer su encabezado, convertir el KMZ y
publicarlo— en una carpeta temporal del sistema operativo (%TEMP% o /tmp), que
se borra al terminar, tanto si la publicación funcionó como si no.

El nombre en disco es el slug generado, nunca el nombre que mandó el cliente.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import tempfile
import threading
from pathlib import Path
from typing import BinaryIO

from geoportal.compartido.domain.vo import SlugCapa
from geoportal.contextos.cargas.application.puertos import ArchivoAlmacenado
from geoportal.contextos.cargas.domain.vo import (
    BYTES_DE_CABECERA,
    CargaRechazada,
    reconocer_formato,
)

log = logging.getLogger(__name__)

_BLOQUE = 64 * 1024


class AlmacenTemporalDeCargas:
    """Implementa `AlmacenDeCargas` con una carpeta temporal por subida."""

    def __init__(self) -> None:
        self._carpetas: dict[str, Path] = {}
        self._cerrojo = threading.Lock()

    def guardar(self, slug: SlugCapa, contenido: BinaryIO, limite_bytes: int) -> ArchivoAlmacenado:
        carpeta = Path(tempfile.mkdtemp(prefix=f"geoportal-{slug.valor}-"))
        with self._cerrojo:
            self._carpetas[slug.valor] = carpeta
        temporal = carpeta / f"{slug.valor}.parcial"
        huella = hashlib.sha256()
        total = 0
        formato = None
        with temporal.open("wb") as salida:
            while bloque := contenido.read(_BLOQUE):
                if formato is None:
                    if len(bloque) < BYTES_DE_CABECERA:
                        raise CargaRechazada("El archivo está vacío o truncado: no contiene "
                                             "una imagen legible.")
                    formato = reconocer_formato(bloque[:BYTES_DE_CABECERA])
                total += len(bloque)
                if total > limite_bytes:
                    raise CargaRechazada("El archivo supera el tamaño máximo permitido de "
                                         f"{limite_bytes // (1024 * 1024)} MB.")
                huella.update(bloque)
                salida.write(bloque)
        if total == 0 or formato is None:
            raise CargaRechazada("El archivo está vacío. Seleccione una ortofoto válida.")
        destino = carpeta / f"{slug.valor}{formato.extension_en_disco}"
        temporal.replace(destino)
        return ArchivoAlmacenado(destino, formato, huella.hexdigest(), total)

    def eliminar(self, slug: SlugCapa) -> None:
        """Borra la carpeta temporal de la subida. Idempotente."""
        with self._cerrojo:
            carpeta = self._carpetas.pop(slug.valor, None)
        if carpeta is not None:
            shutil.rmtree(carpeta, ignore_errors=True)
