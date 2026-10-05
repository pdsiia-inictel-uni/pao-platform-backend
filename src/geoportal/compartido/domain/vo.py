"""Value Objects compartidos por varios contextos."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .excepciones import CoordenadaInvalida, DatoDeDominioInvalido

#: Formato de toda identidad pública (capas, cargas, proyectos). Es la misma
#: regla que sostiene la base de datos con un CHECK: ningún valor aceptado aquí
#: puede alterar la estructura de una URL ni de una consulta OGC.
PATRON_SLUG = r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$"
_SLUG = re.compile(PATRON_SLUG)
_IDENTIFICADOR_OGC = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,62}$")


@dataclass(frozen=True)
class SistemaReferencia:
    """SRC identificado por su código EPSG. Ninguna coordenada circula sin él."""

    codigo_epsg: int

    def __post_init__(self) -> None:
        if not isinstance(self.codigo_epsg, int) or self.codigo_epsg <= 0:
            raise DatoDeDominioInvalido(
                f"El código EPSG debe ser un entero positivo, recibido: {self.codigo_epsg}")

    @property
    def codigo(self) -> str:
        return f"EPSG:{self.codigo_epsg}"

    @property
    def es_geografico(self) -> bool:
        return self.codigo_epsg == 4326

    def __str__(self) -> str:
        return self.codigo


WGS84 = SistemaReferencia(4326)


@dataclass(frozen=True)
class Coordenada:
    """Punto inseparable de su SRC: no hay forma de construirla con dos floats sueltos."""

    x: float
    y: float
    src: SistemaReferencia

    def __post_init__(self) -> None:
        if not (math.isfinite(self.x) and math.isfinite(self.y)):
            raise CoordenadaInvalida("Las componentes de la coordenada deben ser números finitos")

    @staticmethod
    def wgs84(longitud: float, latitud: float) -> Coordenada:
        """Único punto de entrada de coordenadas procedentes del exterior."""
        if not -180.0 <= longitud <= 180.0:
            raise CoordenadaInvalida(
                f"La longitud debe estar entre -180 y 180 grados, recibida: {longitud}")
        if not -90.0 <= latitud <= 90.0:
            raise CoordenadaInvalida(
                f"La latitud debe estar entre -90 y 90 grados, recibida: {latitud}")
        return Coordenada(longitud, latitud, WGS84)

    def _exigir_geografico(self) -> None:
        if not self.src.es_geografico:
            raise CoordenadaInvalida(
                f"Se pidió longitud/latitud sobre una coordenada en {self.src.codigo}")

    @property
    def longitud(self) -> float:
        self._exigir_geografico()
        return self.x

    @property
    def latitud(self) -> float:
        self._exigir_geografico()
        return self.y


@dataclass(frozen=True)
class Extension:
    """Envolvente rectangular en un SRC. Decide si un punto cae en el área útil."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float
    src: SistemaReferencia = WGS84

    def __post_init__(self) -> None:
        if self.min_x >= self.max_x or self.min_y >= self.max_y:
            raise DatoDeDominioInvalido(
                "Extensión degenerada: se esperaba minX<maxX y minY<maxY, recibido "
                f"[{self.min_x}, {self.min_y}, {self.max_x}, {self.max_y}]")

    @staticmethod
    def en_wgs84(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> Extension:
        return Extension(min_lon, min_lat, max_lon, max_lat, WGS84)

    def contiene(self, punto: Coordenada) -> bool:
        if punto.src.codigo_epsg != self.src.codigo_epsg:
            raise DatoDeDominioInvalido(
                f"No se puede comparar una coordenada en {punto.src.codigo} "
                f"con una extensión en {self.src.codigo}")
        return self.min_x <= punto.x <= self.max_x and self.min_y <= punto.y <= self.max_y

    @staticmethod
    def ventana_centrada_en(centro: Coordenada, semilado: float) -> Extension:
        """Base del BBOX que acompaña a una consulta GetFeatureInfo."""
        if semilado <= 0:
            raise DatoDeDominioInvalido("El semilado de la ventana debe ser positivo")
        return Extension(centro.x - semilado, centro.y - semilado,
                         centro.x + semilado, centro.y + semilado, centro.src)

    def como_bbox_ogc(self) -> str:
        return f"{self.min_x},{self.min_y},{self.max_x},{self.max_y}"

    @property
    def anchura(self) -> float:
        return self.max_x - self.min_x

    @property
    def altura(self) -> float:
        return self.max_y - self.min_y


@dataclass(frozen=True)
class SlugCapa:
    """Identidad pública de una capa: lo único que el cliente puede nombrar (anti-SSRF)."""

    valor: str

    def __post_init__(self) -> None:
        if not self.valor or not self.valor.strip():
            raise DatoDeDominioInvalido("El identificador de capa es obligatorio")
        if not _SLUG.match(self.valor):
            raise DatoDeDominioInvalido(
                "Identificador de capa inválido: solo se admiten minúsculas, dígitos y guiones "
                "(3 a 64 caracteres, sin guion inicial ni final)")

    def __str__(self) -> str:
        return self.valor


@dataclass(frozen=True)
class NombreCapa:
    """Nombre cualificado en el servidor de mapas (`workspace:capa`).

    Valor INTERNO: sale del catálogo, nunca de la petición. El patrón restringido
    es la última barrera antes de incrustarlo en una URL saliente hacia GeoServer.
    """

    workspace: str
    capa: str

    def __post_init__(self) -> None:
        for valor, campo in ((self.workspace, "workspace"), (self.capa, "nombre de capa")):
            if not valor or not valor.strip():
                raise DatoDeDominioInvalido(f"El {campo} es obligatorio")
            if not _IDENTIFICADOR_OGC.match(valor):
                raise DatoDeDominioInvalido(
                    f"El {campo} contiene caracteres no admitidos para un identificador OGC: {valor}")

    @property
    def cualificado(self) -> str:
        return f"{self.workspace}:{self.capa}"

    @staticmethod
    def desde_cualificado(valor: str, workspace_por_defecto: str) -> NombreCapa:
        if ":" not in valor:
            return NombreCapa(workspace_por_defecto, valor)
        workspace, capa = valor.split(":", 1)
        return NombreCapa(workspace, capa)

    def __str__(self) -> str:
        return self.cualificado
