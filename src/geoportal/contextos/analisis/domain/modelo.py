"""Muestra de píxel: bandas, color, «sin dato» y coordenada UTM."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

from geoportal.compartido.domain.excepciones import DatoDeDominioInvalido
from geoportal.compartido.domain.vo import Coordenada, SistemaReferencia, SlugCapa
from geoportal.contextos.catalogo.domain.modelo import CapaRaster

MINIMO, MAXIMO = 0, 255
ROJO, VERDE, AZUL, ALFA = "RED_BAND", "GREEN_BAND", "BLUE_BAND", "ALPHA_BAND"


@dataclass(frozen=True)
class ValorBanda:
    nombre: str
    valor: float

    def __post_init__(self) -> None:
        if not self.nombre or not self.nombre.strip():
            raise DatoDeDominioInvalido("La banda debe tener nombre")
        if not math.isfinite(self.valor):
            raise DatoDeDominioInvalido(f"El valor de la banda {self.nombre} no es un número finito")
        object.__setattr__(self, "nombre", self.nombre.strip())

    @property
    def es_octeto(self) -> bool:
        return MINIMO <= self.valor <= MAXIMO and self.valor == round(self.valor)


def buscar_banda(bandas: list[ValorBanda], nombre: str) -> ValorBanda | None:
    return next((b for b in bandas if b.nombre.upper() == nombre), None)


@dataclass(frozen=True)
class ColorRgba:
    rojo: int
    verde: int
    azul: int
    alfa: int

    def __post_init__(self) -> None:
        for valor, nombre in ((self.rojo, "rojo"), (self.verde, "verde"),
                              (self.azul, "azul"), (self.alfa, "alfa")):
            if not MINIMO <= valor <= MAXIMO:
                raise DatoDeDominioInvalido(
                    f"La componente {nombre} debe estar entre 0 y 255, recibida: {valor}")

    @staticmethod
    def desde_bandas(bandas: list[ValorBanda]) -> ColorRgba | None:
        """Solo con R, G y B presentes y en 8 bits. Una imagen de 16 bits o un
        índice NO tienen un color que se pueda mostrar como hex sin inventarlo."""
        r, g, b = (buscar_banda(bandas, n) for n in (ROJO, VERDE, AZUL))
        a = buscar_banda(bandas, ALFA)
        if r is None or g is None or b is None:
            return None
        if not (r.es_octeto and g.es_octeto and b.es_octeto and (a is None or a.es_octeto)):
            return None
        return ColorRgba(int(r.valor), int(g.valor), int(b.valor), int(a.valor) if a else MAXIMO)

    @property
    def hex(self) -> str:
        return f"#{self.rojo:02X}{self.verde:02X}{self.azul:02X}"

    @property
    def rgb(self) -> str:
        return f"rgb({self.rojo}, {self.verde}, {self.azul})"


class PoliticaPixelSinDato:
    """«Sin dato» —fuera del vuelo, alfa 0 o valores centinela— nunca se muestra
    como un negro que parezca una medición."""

    UMBRAL_CENTINELA = 1e30

    def es_sin_dato(self, bandas: list[ValorBanda]) -> bool:
        if not bandas:
            return True
        alfa = buscar_banda(bandas, ALFA)
        if alfa is not None and alfa.valor == MINIMO:
            return True
        valores = [b for b in bandas if b.nombre.upper() != ALFA]
        return bool(valores) and all(abs(b.valor) >= self.UMBRAL_CENTINELA for b in valores)


@dataclass(frozen=True)
class CoordenadaUtm:
    zona: int
    hemisferio_sur: bool
    este: float
    norte: float

    def __post_init__(self) -> None:
        if not 1 <= self.zona <= 60:
            raise DatoDeDominioInvalido(f"La zona UTM debe estar entre 1 y 60, recibida: {self.zona}")

    @property
    def src(self) -> SistemaReferencia:
        return SistemaReferencia((32700 if self.hemisferio_sur else 32600) + self.zona)

    @property
    def designacion(self) -> str:
        return f"{self.zona}{'S' if self.hemisferio_sur else 'N'}"


class ConversorUtm:
    """WGS84 → UTM con las series de Krüger (precisión submétrica en la zona)."""

    A = 6_378_137.0
    F = 1.0 / 298.257223563
    K0 = 0.9996
    FALSO_ESTE = 500_000.0
    FALSO_NORTE_SUR = 10_000_000.0

    @staticmethod
    def zona_de(longitud: float) -> int:
        return min(60, max(1, math.floor((longitud + 180) / 6) + 1))

    def convertir(self, punto: Coordenada) -> CoordenadaUtm:
        latitud, longitud = punto.latitud, punto.longitud
        zona = self.zona_de(longitud)
        lambda0 = math.radians((zona - 1) * 6 - 180 + 3)
        phi, lam = math.radians(latitud), math.radians(longitud)
        e = math.sqrt(self.F * (2 - self.F))
        e2 = e * e
        n = self.A / math.sqrt(1 - (e * math.sin(phi)) ** 2)
        t = math.tan(phi) ** 2
        c = (e * math.cos(phi)) ** 2 / (1 - e2)
        a = math.cos(phi) * (lam - lambda0)
        m = self.A * ((1 - e2 / 4 - 3 * e ** 4 / 64 - 5 * e ** 6 / 256) * phi
                      - (3 * e2 / 8 + 3 * e ** 4 / 32 + 45 * e ** 6 / 1024) * math.sin(2 * phi)
                      + (15 * e ** 4 / 256 + 45 * e ** 6 / 1024) * math.sin(4 * phi)
                      - (35 * e ** 6 / 3072) * math.sin(6 * phi))
        este = self.K0 * n * (a + (1 - t + c) * a ** 3 / 6
                              + (5 - 18 * t + t * t + 72 * c) * a ** 5 / 120) + self.FALSO_ESTE
        norte = self.K0 * (m + n * math.tan(phi) * (
            a ** 2 / 2 + (5 - t + 9 * c + 4 * c * c) * a ** 4 / 24
            + (61 - 58 * t + t * t + 600 * c) * a ** 6 / 720))
        sur = latitud < 0
        if sur:
            norte += self.FALSO_NORTE_SUR
        return CoordenadaUtm(zona, sur, este, norte)


@dataclass(frozen=True)
class MuestraPixel:
    capa: SlugCapa
    coordenada: Coordenada
    utm: CoordenadaUtm | None
    consultado_en: datetime
    bandas: tuple[ValorBanda, ...] = field(default_factory=tuple)
    color: ColorRgba | None = None
    sin_dato: bool = False


class EnsambladorMuestraPixel:
    def __init__(self, politica: PoliticaPixelSinDato, conversor: ConversorUtm) -> None:
        self._politica = politica
        self._conversor = conversor

    def ensamblar(self, capa: CapaRaster, punto: Coordenada, bandas: list[ValorBanda],
                  consultado_en: datetime) -> MuestraPixel:
        utm = self._conversor.convertir(punto)
        if not capa.contiene(punto) or self._politica.es_sin_dato(bandas):
            return MuestraPixel(capa.slug, punto, utm, consultado_en, (), None, True)
        return MuestraPixel(capa.slug, punto, utm, consultado_en, tuple(bandas),
                            ColorRgba.desde_bandas(bandas), False)
