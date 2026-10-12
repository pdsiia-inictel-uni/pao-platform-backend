"""Puertos del contexto de cargas."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Protocol

from geoportal.compartido.domain.vo import SlugCapa
from geoportal.contextos.cargas.domain.vo import FormatoDeCarga, MetadatosGeoTiff


@dataclass(frozen=True)
class ArchivoAlmacenado:
    ruta: Path
    formato: FormatoDeCarga
    sha256: str
    tamano_bytes: int


class AlmacenDeCargas(Protocol):
    """Almacén TEMPORAL: el archivo solo existe mientras dura la subida. La capa
    publicada vive únicamente en GeoServer."""

    def guardar(self, slug: SlugCapa, contenido: BinaryIO, limite_bytes: int) -> ArchivoAlmacenado:
        """Copia verificando firma y tamaño REAL mientras escribe."""

    def eliminar(self, slug: SlugCapa) -> None:
        """Borra la copia temporal. Se llama SIEMPRE al terminar la subida."""


class InspectorGeoTiff(Protocol):
    def inspeccionar(self, archivo: Path) -> MetadatosGeoTiff: ...


@dataclass
class RasterConvertido:
    """Resultado de convertir un KMZ: el paquete a publicar y lo que se sabe de él.

    `cerrar()` borra el directorio temporal; hay que llamarlo siempre.
    """

    archivo: Path
    metadatos: MetadatosGeoTiff
    avisos: list[str] = field(default_factory=list)
    _temporal: Path | None = None
    _borrar: object = None

    def cerrar(self) -> None:
        if callable(self._borrar) and self._temporal is not None:
            self._borrar(self._temporal)


class ConversorKmz(Protocol):
    def convertir(self, kmz: Path, slug: SlugCapa) -> RasterConvertido: ...
