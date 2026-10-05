"""Almacén de capas subidas en disco.

El directorio queda FUERA de cualquier ruta servida por HTTP: lo que entra aquí
no vuelve a salir por la web. El nombre en disco es el slug generado, nunca el
nombre que mandó el cliente.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import BinaryIO

from geoportal.compartido.domain.vo import SlugCapa
from geoportal.contextos.cargas.application.puertos import ArchivoAlmacenado
from geoportal.contextos.cargas.domain.vo import (
    BYTES_DE_CABECERA,
    CargaRechazada,
    FormatoDeCarga,
    reconocer_formato,
)

log = logging.getLogger(__name__)

_PARCIAL = ".parcial"
_BLOQUE = 64 * 1024


class AlmacenDeCargasEnDisco:
    def __init__(self, directorio: Path) -> None:
        self.directorio = directorio.resolve()
        self.directorio.mkdir(parents=True, exist_ok=True)
        log.info("Directorio de cargas: %s", self.directorio)

    def _ruta(self, slug: SlugCapa, sufijo: str) -> Path:
        ruta = (self.directorio / (slug.valor + sufijo)).resolve()
        if not ruta.is_relative_to(self.directorio):
            raise RuntimeError(f"La ruta calculada se sale del directorio de cargas: {ruta}")
        return ruta

    def guardar(self, slug: SlugCapa, contenido: BinaryIO, limite_bytes: int) -> ArchivoAlmacenado:
        temporal = self._ruta(slug, _PARCIAL)
        huella = hashlib.sha256()
        total = 0
        formato: FormatoDeCarga | None = None
        try:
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
            destino = self._ruta(slug, formato.extension_en_disco)
            temporal.replace(destino)
            return ArchivoAlmacenado(destino, formato, huella.hexdigest(), total)
        except BaseException:
            temporal.unlink(missing_ok=True)
            raise

    def eliminar(self, slug: SlugCapa) -> None:
        for sufijo in (_PARCIAL, *(f.extension_en_disco for f in FormatoDeCarga)):
            try:
                self._ruta(slug, sufijo).unlink(missing_ok=True)
            except OSError as exc:
                log.warning("No se pudo borrar %s%s: %s", slug.valor, sufijo, exc)
