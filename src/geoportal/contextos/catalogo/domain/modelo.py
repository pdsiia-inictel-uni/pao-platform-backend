"""Capa Ráster del catálogo curado y sus parcelas."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

from geoportal.compartido.domain.excepciones import CapaNoEncontrada, DatoDeDominioInvalido
from geoportal.compartido.domain.vo import (
    Coordenada,
    Extension,
    NombreCapa,
    SistemaReferencia,
    SlugCapa,
)


@dataclass(frozen=True)
class Hectarea:
    valor: Decimal

    def __post_init__(self) -> None:
        if self.valor < 0:
            raise DatoDeDominioInvalido(f"Una superficie no puede ser negativa, recibida: {self.valor}")
        object.__setattr__(self, "valor", Decimal(self.valor).quantize(Decimal("0.0001"),
                                                                       rounding=ROUND_HALF_UP))

    def mas(self, otra: Hectarea) -> Hectarea:
        return Hectarea(self.valor + otra.valor)


HECTAREA_CERO = Hectarea(Decimal(0))


@dataclass(frozen=True)
class Parcela:
    id: int | None
    codigo: str
    nombre: str | None
    superficie: Hectarea

    def __post_init__(self) -> None:
        if not self.codigo or not self.codigo.strip():
            raise DatoDeDominioInvalido("La parcela requiere un código")


@dataclass(frozen=True)
class CapaRaster:
    """Ortofoto consultable. También la forma en que una carga subida se consulta."""

    id: int | None
    slug: SlugCapa
    nombre_capa: NombreCapa
    titulo: str
    descripcion: str | None
    srid_nativo: SistemaReferencia
    extension: Extension
    gsd_cm: Decimal | None
    fecha_captura: date | None
    sensor: str | None
    publicada: bool
    bandas: tuple[str, ...] = field(default_factory=tuple)
    parcelas: tuple[Parcela, ...] = field(default_factory=tuple)

    def contiene(self, punto: Coordenada) -> bool:
        return self.extension.contiene(punto)

    def exigir_consultable(self) -> None:
        """Defensa en profundidad: aunque el repositorio ya filtre, una capa no
        publicada no existe para la API."""
        if not self.publicada:
            raise CapaNoEncontrada(self.slug.valor)

    @property
    def superficie_total(self) -> Hectarea:
        total = HECTAREA_CERO
        for parcela in self.parcelas:
            total = total.mas(parcela.superficie)
        return total


class CapaRasterRepositorio(Protocol):
    def listar_publicadas(self) -> list[CapaRaster]: ...

    def buscar_publicada_por_slug(self, slug: SlugCapa) -> CapaRaster | None: ...
