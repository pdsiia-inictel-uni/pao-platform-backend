"""Carga (capa subida a un proyecto), su identidad y la política de admisión."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from geoportal.compartido.domain.excepciones import CuotaAgotada
from geoportal.compartido.domain.vo import (
    Extension,
    NombreCapa,
    SistemaReferencia,
    SlugCapa,
)
from geoportal.contextos.catalogo.domain.modelo import CapaRaster

from .vo import (
    CargaRechazada,
    EstadoSrc,
    LimitesDeCarga,
    MetadatosGeoTiff,
    TipoDato,
    TipoProducto,
)

PREFIJO = "carga-"
_ALFABETO = "abcdefghijklmnopqrstuvwxyz0123456789"
_LONGITUD_ALEATORIA = 26


def nuevo_slug_de_carga() -> SlugCapa:
    """URL-capacidad: «carga-» + 26 caracteres de un generador criptográfico
    (~134 bits). No adivinable ⇒ efectivamente privada sin sesiones."""
    return SlugCapa(PREFIJO + "".join(secrets.choice(_ALFABETO) for _ in range(_LONGITUD_ALEATORIA)))


class CuotaDeCargasAgotada(CuotaAgotada):
    def __init__(self, maximo: int) -> None:
        super().__init__(f"Ha alcanzado el máximo de {maximo} ortofotos publicadas. Elimine un "
                         "proyecto que ya no necesite para poder cargar otra.")


@dataclass(frozen=True)
class Carga:
    id: int | None
    slug: SlugCapa
    nombre_capa: NombreCapa
    titulo: str
    srid_nativo: SistemaReferencia
    extension: Extension
    gsd_cm: Decimal | None
    bandas: tuple[str, ...]
    archivo_sha256: str
    tamano_bytes: int
    ip_origen: str | None
    creado_en: datetime
    tipo_producto: TipoProducto = TipoProducto.ORTOMOSAICO
    tipo_dato: TipoDato = TipoDato.DESCONOCIDO
    proyecto_id: int | None = None
    vuelo_id: int | None = None

    def como_capa_consultable(self) -> CapaRaster:
        return CapaRaster(
            id=None, slug=self.slug, nombre_capa=self.nombre_capa, titulo=self.titulo,
            descripcion=None, srid_nativo=self.srid_nativo, extension=self.extension,
            gsd_cm=self.gsd_cm, fecha_captura=None, sensor=None, publicada=True,
            bandas=self.bandas, parcelas=(),
        )


class CargaRepositorio(Protocol):
    def guardar(self, carga: Carga) -> Carga: ...

    def buscar_por_slug(self, slug: SlugCapa) -> Carga | None: ...

    def eliminar(self, slug: SlugCapa) -> bool: ...

    def contar_de_origen(self, ip_origen: str | None) -> int: ...


_PERU = (-81.5, -68.5, -18.6, 0.2)  # lon_min, lon_max, lat_min, lat_max


@dataclass(frozen=True)
class PoliticaDeCarga:
    """Qué se admite y qué avisos merece. Todo lo que el usuario puede corregir
    se rechaza con un mensaje que le dice cómo."""

    limites: LimitesDeCarga = field()

    def exigir_tamano_admisible(self, tamano_bytes: int) -> None:
        if tamano_bytes <= 0:
            raise CargaRechazada("El archivo está vacío. Seleccione una ortofoto válida.")
        if tamano_bytes > self.limites.tamano_maximo_bytes:
            raise CargaRechazada(
                f"El archivo supera el tamaño máximo permitido de {self.limites.tamano_maximo_mb} MB.")

    def exigir_cuota(self, publicadas: int) -> None:
        if publicadas >= self.limites.max_cargas_por_origen:
            raise CuotaDeCargasAgotada(self.limites.max_cargas_por_origen)

    def validar(self, metadatos: MetadatosGeoTiff,
                tipo: TipoProducto = TipoProducto.ORTOMOSAICO) -> list[str]:
        self._exigir_dimensiones_razonables(metadatos)
        self._exigir_bandas_admisibles(metadatos, tipo)
        self._exigir_sistema_de_referencia(metadatos)
        self._exigir_extension_coherente(metadatos)
        return self._avisos(metadatos, tipo)

    def _exigir_dimensiones_razonables(self, m: MetadatosGeoTiff) -> None:
        if m.anchura_px <= 0 or m.altura_px <= 0:
            raise CargaRechazada(
                "El archivo no declara unas dimensiones válidas: puede estar dañado o incompleto.")
        if m.pixeles_totales > self.limites.pixeles_maximos:
            raise CargaRechazada(
                f"La imagen declara {m.pixeles_totales // 1_000_000} megapíxeles y el máximo "
                f"admitido es {self.limites.megapixeles_maximos}. Reduzca la resolución o recorte "
                "el área antes de subirla.")

    def _exigir_bandas_admisibles(self, m: MetadatosGeoTiff, tipo: TipoProducto) -> None:
        bandas = m.numero_de_bandas
        if bandas > 0 and m.es_monobanda:
            if m.con_paleta or tipo is TipoProducto.INDICE_VEGETACION:
                return
            raise CargaRechazada(
                f"El archivo tiene {bandas} banda(s) y se esperan al menos "
                f"{self.limites.bandas_minimas}: no parece una ortofoto en color, sino una banda "
                "de valores. Si es un índice de vegetación (NDVI, NDRE, GNDVI…), elija el tipo "
                "«Índice de vegetación» al subirlo; si es un "
                f"{tipo.etiqueta.lower()}, expórtelo en color (RGB o RGBA).")
        if bandas < self.limites.bandas_minimas:
            raise CargaRechazada(
                f"El archivo tiene {bandas} banda(s) y se esperan al menos "
                f"{self.limites.bandas_minimas}: no parece una ortofoto en color.")
        if bandas > self.limites.bandas_maximas:
            raise CargaRechazada(
                f"El archivo tiene {bandas} bandas y el visor solo sabe componer hasta "
                f"{self.limites.bandas_maximas} (RGB o RGBA). Si es una imagen multiespectral, "
                "exporte una composición en color verdadero (bandas roja, verde y azul) antes de "
                "subirla; si lo que quiere ver es un índice, calcúlelo y súbalo como «Índice de "
                "vegetación» de una sola banda.")

    @staticmethod
    def _exigir_sistema_de_referencia(m: MetadatosGeoTiff) -> None:
        if m.estado_src is EstadoSrc.AUSENTE:
            raise CargaRechazada(
                "El archivo no declara ningún sistema de referencia: es un TIFF corriente, no un "
                "GeoTIFF georreferenciado. Sin esa información no se puede saber a qué lugar del "
                "mundo corresponde la imagen, y suponerlo colocaría la ortofoto en un sitio "
                "equivocado. Vuelva a exportarla desde su software de fotogrametría indicando el "
                "sistema de coordenadas del vuelo (en el Perú, habitualmente UTM 17S, 18S o 19S).")
        if m.estado_src is EstadoSrc.NO_RESOLUBLE:
            raise CargaRechazada(
                "El archivo declara una proyección que no corresponde a ningún código EPSG "
                "conocido, así que no es posible reproyectarla al mapa. Vuelva a exportar la "
                "ortofoto usando un sistema de coordenadas estándar, identificado por su código "
                "EPSG.")
        if m.codigo_epsg is None or m.codigo_epsg <= 0:
            raise CargaRechazada(
                "El sistema de referencia del archivo no pudo interpretarse correctamente.")

    @staticmethod
    def _exigir_extension_coherente(m: MetadatosGeoTiff) -> None:
        e = m.extension_wgs84
        if e is None:
            raise CargaRechazada(
                "No se pudo determinar el área que cubre la ortofoto. El archivo declara un "
                "sistema de referencia, pero sus coordenadas no son coherentes con él.")
        if not (e.min_x >= -180 and e.max_x <= 180 and e.min_y >= -90 and e.max_y <= 90):
            raise CargaRechazada(
                f"El sistema de referencia declarado (EPSG:{m.codigo_epsg}) no concuerda con las "
                "coordenadas del archivo: al reproyectarlo, la ortofoto queda fuera de los "
                "límites del planeta. Compruebe que el código EPSG asignado sea realmente el del "
                "vuelo.")

    @staticmethod
    def _avisos(m: MetadatosGeoTiff, tipo: TipoProducto) -> list[str]:
        avisos: list[str] = []
        if m.es_monobanda:
            if (tipo is TipoProducto.INDICE_VEGETACION and not m.con_paleta
                    and not m.tipo_dato.es_decimal):
                avisos.append(
                    f"El índice viene en {m.tipo_dato.descripcion}, no en decimales: se mostrará "
                    "en escala de grises y la consulta de píxel devolverá el valor tal como está "
                    "guardado. La rampa de color del índice se aplica a valores decimales entre "
                    "−1 y 1.")
        else:
            if not m.tiene_canal_alfa:
                avisos.append(
                    "La ortofoto no tiene canal de transparencia (alfa). Las zonas sin cobertura "
                    "se verán como un marco negro y la consulta de píxel las reportará como color "
                    "negro real, no como «sin dato».")
            if m.tipo_dato.supera_ocho_bits:
                avisos.append(
                    f"La imagen tiene {m.tipo_dato.bits} bits por banda. El servidor de mapas la "
                    "mostrará con poco contraste (más oscura de lo que es) y la consulta de píxel "
                    "dará los valores en esa escala. Para verla con sus colores reales, expórtela "
                    "en 8 bits por banda.")
            if tipo is TipoProducto.INDICE_VEGETACION:
                avisos.append(
                    "El índice llega ya coloreado (RGB): se mostrará tal cual y la consulta de "
                    "píxel devolverá colores, no el valor del índice. Para consultar el valor, "
                    "súbalo como GeoTIFF de una sola banda.")
        e = m.extension_wgs84
        if e is not None and not (e.max_x >= _PERU[0] and e.min_x <= _PERU[1]
                                  and e.max_y >= _PERU[2] and e.min_y <= _PERU[3]):
            avisos.append("El área de la ortofoto queda fuera del Perú. Si no es lo que esperaba, "
                          "revise el sistema de coordenadas con el que la exportó.")
        if m.gsd_cm is None:
            avisos.append(
                "No se pudo deducir la resolución (cm/píxel) del archivo. La consulta de píxel "
                "usará la resolución por defecto del sistema, así que el valor devuelto puede "
                "corresponder a un punto ligeramente desplazado del clic.")
        return avisos
