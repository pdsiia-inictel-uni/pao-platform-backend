"""Value Objects de la carga de capas."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum

from geoportal.compartido.domain.excepciones import DatoDeDominioInvalido, EntradaRechazada
from geoportal.compartido.domain.vo import Extension


class CargaRechazada(EntradaRechazada):
    """El archivo subido no sirve. Su mensaje se entrega tal cual al usuario."""


class TipoDato(Enum):
    BYTE = (8, False, "enteros de 8 bits")
    UINT16 = (16, False, "enteros sin signo de 16 bits")
    INT16 = (16, False, "enteros de 16 bits")
    UINT32 = (32, False, "enteros sin signo de 32 bits")
    INT32 = (32, False, "enteros de 32 bits")
    FLOAT32 = (32, True, "decimales de 32 bits")
    FLOAT64 = (64, True, "decimales de 64 bits")
    DESCONOCIDO = (0, False, "tipo desconocido")

    @property
    def bits(self) -> int:
        return self.value[0]

    @property
    def es_decimal(self) -> bool:
        return self.value[1]

    @property
    def descripcion(self) -> str:
        return self.value[2]

    @property
    def supera_ocho_bits(self) -> bool:
        return self.bits > 8

    @staticmethod
    def desde(valor: str | None) -> TipoDato:
        if not valor or not valor.strip():
            return TipoDato.DESCONOCIDO
        try:
            return TipoDato[valor.strip()]
        except KeyError:
            return TipoDato.DESCONOCIDO


class Representacion(Enum):
    COLOR = "COLOR"
    RAMPA_INDICE = "RAMPA_INDICE"


class TipoProducto(Enum):
    """Qué representa la capa. Lo declara el usuario: no se deduce del archivo
    (un GeoTIFF RGB puede ser un ortomosaico o una escena satelital)."""

    ORTOMOSAICO = ("Ortomosaico de dron", "ortomosaico", "ortomosaicos")
    INDICE_VEGETACION = ("Índice de vegetación", "índice de vegetación", "índices de vegetación")
    MAPA_CALOR = ("Mapa de calor", "mapa de calor", "mapas de calor")
    IMAGEN_SATELITAL = ("Imagen satelital", "imagen satelital", "imágenes satelitales")

    @property
    def etiqueta(self) -> str:
        return self.value[0]

    def nombre_para(self, cantidad: int) -> str:
        return self.value[1] if cantidad == 1 else self.value[2]

    @staticmethod
    def desde(valor: str | None) -> TipoProducto:
        if not valor or not valor.strip():
            return TipoProducto.ORTOMOSAICO
        try:
            return TipoProducto[valor.strip().upper()]
        except KeyError:
            raise CargaRechazada(
                "El tipo de capa indicado no existe. Tipos admitidos: ortomosaico de dron, "
                "índice de vegetación, mapa de calor e imagen satelital.") from None

    def representacion(self, bandas: int, tipo_dato: TipoDato | None) -> Representacion:
        monobanda = 1 <= bandas <= 2
        if (self is TipoProducto.INDICE_VEGETACION and monobanda
                and tipo_dato is not None and tipo_dato.es_decimal):
            return Representacion.RAMPA_INDICE
        return Representacion.COLOR


class EstadoSrc(Enum):
    DECLARADO = "DECLARADO"
    AUSENTE = "AUSENTE"
    NO_RESOLUBLE = "NO_RESOLUBLE"


_NOMBRES_RGBA = ("RED_BAND", "GREEN_BAND", "BLUE_BAND", "ALPHA_BAND")


def nombres_de_bandas(numero: int, con_paleta: bool) -> tuple[str, ...]:
    """Mismos nombres que expone GeoServer en GetFeatureInfo."""
    if numero == 1:
        return ("PALETTE_INDEX" if con_paleta else "GRAY_INDEX",)
    if numero == 2:
        return ("GRAY_INDEX", "ALPHA_BAND")
    return nombres_de_bandas_rgba(numero)


def nombres_de_bandas_rgba(numero: int) -> tuple[str, ...]:
    return tuple(_NOMBRES_RGBA[i] if i < len(_NOMBRES_RGBA) else f"BAND_{i + 1}"
                 for i in range(max(0, numero)))


@dataclass(frozen=True)
class MetadatosGeoTiff:
    """Lo que se lee del encabezado ANTES de entregar el archivo a GeoServer."""

    estado_src: EstadoSrc
    codigo_epsg: int | None
    extension_wgs84: Extension | None
    anchura_px: int
    altura_px: int
    nombres_bandas: tuple[str, ...] = field(default_factory=tuple)
    gsd_cm: Decimal | None = None
    tipo_dato: TipoDato = TipoDato.DESCONOCIDO
    con_paleta: bool = False

    @property
    def numero_de_bandas(self) -> int:
        return len(self.nombres_bandas)

    @property
    def pixeles_totales(self) -> int:
        return self.anchura_px * self.altura_px

    @property
    def tiene_canal_alfa(self) -> bool:
        return "ALPHA_BAND" in self.nombres_bandas

    @property
    def es_monobanda(self) -> bool:
        n = self.numero_de_bandas
        return n == 1 or (n == 2 and self.tiene_canal_alfa)


@dataclass(frozen=True)
class LimitesDeCarga:
    tamano_maximo_bytes: int
    megapixeles_maximos: int
    bandas_minimas: int
    bandas_maximas: int
    max_cargas_por_origen: int

    def __post_init__(self) -> None:
        if self.tamano_maximo_bytes <= 0:
            raise DatoDeDominioInvalido("El tamaño máximo debe ser positivo")
        if self.megapixeles_maximos <= 0:
            raise DatoDeDominioInvalido("El límite de megapíxeles debe ser positivo")
        if self.bandas_minimas < 1 or self.bandas_maximas < self.bandas_minimas:
            raise DatoDeDominioInvalido(
                f"El rango de bandas admitidas es incoherente: "
                f"{self.bandas_minimas}..{self.bandas_maximas}")
        if self.max_cargas_por_origen <= 0:
            raise DatoDeDominioInvalido("El máximo de cargas por origen debe ser positivo")

    @property
    def pixeles_maximos(self) -> int:
        return self.megapixeles_maximos * 1_000_000

    @property
    def tamano_maximo_mb(self) -> int:
        return self.tamano_maximo_bytes // (1024 * 1024)


class FormatoDeCarga(Enum):
    GEOTIFF = ".tif"
    KMZ = ".kmz"

    @property
    def extension_en_disco(self) -> str:
        return self.value


BYTES_DE_CABECERA = 4


def es_tiff(cabecera: bytes) -> bool:
    if len(cabecera) < BYTES_DE_CABECERA:
        return False
    if cabecera[:2] == b"II":
        magico = cabecera[2] | (cabecera[3] << 8)
    elif cabecera[:2] == b"MM":
        magico = (cabecera[2] << 8) | cabecera[3]
    else:
        return False
    return magico in (42, 43)  # TIFF clásico y BigTIFF


def es_zip(cabecera: bytes) -> bool:
    return len(cabecera) >= BYTES_DE_CABECERA and cabecera[:4] == b"PK\x03\x04"


def reconocer_formato(cabecera: bytes) -> FormatoDeCarga:
    """Por la FIRMA de los primeros bytes, nunca por el nombre."""
    if es_tiff(cabecera):
        return FormatoDeCarga.GEOTIFF
    if es_zip(cabecera):
        return FormatoDeCarga.KMZ
    raise CargaRechazada(
        "El contenido del archivo no corresponde a ninguno de los formatos admitidos, aunque su "
        "nombre lo parezca. Suba la ortofoto como GeoTIFF (.tif o .tiff) o como KMZ (.kmz) con "
        "una superposición de imagen.")


@dataclass(frozen=True)
class RecuadroGeografico:
    """`<LatLonBox>` de un KMZ, validado."""

    norte: float
    sur: float
    este: float
    oeste: float

    def __post_init__(self) -> None:
        import math
        for valor, campo in ((self.norte, "north"), (self.sur, "south"),
                             (self.este, "east"), (self.oeste, "west")):
            if not math.isfinite(valor):
                raise CargaRechazada(f"El <LatLonBox> del KMZ tiene un valor no numérico en <{campo}>.")
        if self.norte > 90 or self.sur < -90:
            raise CargaRechazada(
                f"El <LatLonBox> del KMZ declara latitudes fuera de rango (north={self.norte}, "
                f"south={self.sur}). Revise la exportación del ortomosaico.")
        if self.este > 180 or self.oeste < -180:
            raise CargaRechazada(
                f"El <LatLonBox> del KMZ declara longitudes fuera de rango (east={self.este}, "
                f"west={self.oeste}). Revise la exportación del ortomosaico.")
        if self.norte <= self.sur:
            raise CargaRechazada(
                f"El <LatLonBox> del KMZ no es válido: north ({self.norte}) debe ser mayor que "
                f"south ({self.sur}).")
        if self.este <= self.oeste:
            raise CargaRechazada(
                f"El <LatLonBox> del KMZ no es válido: east ({self.este}) debe ser mayor que west "
                f"({self.oeste}). No se admiten superposiciones que crucen el antimeridiano.")

    @property
    def ancho_grados(self) -> float:
        return self.este - self.oeste

    @property
    def alto_grados(self) -> float:
        return self.norte - self.sur


def _numero_plano(valor: float) -> str:
    texto = format(Decimal(repr(valor)), "f")
    return texto


@dataclass(frozen=True)
class WorldFile:
    """World file de una superposición sin rotar: el origen es el CENTRO del
    píxel superior izquierdo, no su esquina."""

    tam_pixel_x: float
    rotacion_fila: float
    rotacion_columna: float
    tam_pixel_y: float
    origen_x: float
    origen_y: float

    @staticmethod
    def para_superposicion(recuadro: RecuadroGeografico, ancho_px: int, alto_px: int) -> WorldFile:
        if ancho_px <= 0 or alto_px <= 0:
            raise CargaRechazada(
                f"La imagen del KMZ declara unas dimensiones inválidas ({ancho_px}×{alto_px}): "
                "puede estar dañada o incompleta.")
        tx = recuadro.ancho_grados / ancho_px
        ty = -recuadro.alto_grados / alto_px
        return WorldFile(tx, 0.0, 0.0, ty, recuadro.oeste + tx / 2, recuadro.norte + ty / 2)

    def contenido(self) -> str:
        valores = (self.tam_pixel_x, self.rotacion_fila, self.rotacion_columna,
                   self.tam_pixel_y, self.origen_x, self.origen_y)
        return "".join(_numero_plano(v) + "\n" for v in valores)


_TITULO_POR_DEFECTO = "Ortofoto cargada"


def titulo_desde_nombre_de_archivo(nombre_original: str | None) -> str:
    """Texto de PRESENTACIÓN saneado. Nunca se usa para construir una ruta."""
    if not nombre_original or not nombre_original.strip():
        return _TITULO_POR_DEFECTO
    base = re.split(r"[\\/]", nombre_original)[-1]
    if base.startswith("."):
        return _TITULO_POR_DEFECTO
    punto = base.rfind(".")
    if punto > 0:
        base = base[:punto]
    limpio = "".join(c if (unicodedata.category(c)[0] in "LN" or c in " ._-") else " " for c in base)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    limpio = re.sub(r"^[._\-\s]+", "", limpio)
    limpio = re.sub(r"[._\-\s]+$", "", limpio)
    if len(limpio) > 120:
        limpio = limpio[:120].strip()
    return limpio or _TITULO_POR_DEFECTO
