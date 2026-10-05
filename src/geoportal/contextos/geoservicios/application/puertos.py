"""Puerto de publicación de capas en el servidor de mapas."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Protocol

from geoportal.compartido.domain.vo import NombreCapa


class FormatoDePublicacion(Enum):
    """Cómo se entrega el archivo a GeoServer (segmento REST y tipo de contenido)."""

    GEOTIFF = ("file.geotiff", "image/tiff")
    WORLDIMAGE = ("file.worldimage", "application/zip")

    @property
    def segmento_rest(self) -> str:
        return self.value[0]

    @property
    def tipo_contenido(self) -> str:
        return self.value[1]


class PublicadorDeCapas(Protocol):
    def publicar(self, nombre: NombreCapa, archivo: Path, formato: FormatoDePublicacion) -> None:
        """Publica y COMPRUEBA que quedó en el workspace pedido; si no, la retira y lanza."""

    def despublicar(self, nombre: NombreCapa) -> None:
        """Retira la capa. Una capa que ya no existe no es un error."""
