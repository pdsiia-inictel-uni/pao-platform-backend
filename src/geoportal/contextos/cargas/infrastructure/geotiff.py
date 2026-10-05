"""Inspector de GeoTIFF: lee el ENCABEZADO (IFD y GeoKeys), nunca los píxeles.

Sustituye a GeoTools/GDAL sin dependencias nativas propias: solo pyproj para
resolver el EPSG y reproyectar la envolvente. Leer únicamente el encabezado no
es una limitación sino una defensa: un archivo de 80 KB puede DECLARAR 40.000
megapíxeles comprimidos; aquí se lee la declaración y la política la rechaza
antes de que nadie intente descomprimirla. Quien dibuja los píxeles es
GeoServer.

Soporta TIFF clásico (42) y BigTIFF (43), en los dos órdenes de bytes, con
georreferencia por ModelTiepoint + ModelPixelScale o por ModelTransformation.
"""

from __future__ import annotations

import logging
import struct
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from pyproj import CRS, Transformer
from pyproj.exceptions import CRSError

from geoportal.compartido.domain.vo import Extension
from geoportal.contextos.cargas.domain.vo import (
    CargaRechazada,
    EstadoSrc,
    MetadatosGeoTiff,
    TipoDato,
    nombres_de_bandas,
)

log = logging.getLogger(__name__)

# Etiquetas TIFF / GeoTIFF que interesan.
_ANCHO, _ALTO, _BITS, _FOTOMETRIA, _MUESTRAS, _EXTRA, _FORMATO_MUESTRA = (
    256, 257, 258, 262, 277, 338, 339)
_ESCALA, _PUNTO_DE_ANCLAJE, _TRANSFORMACION = 33550, 33922, 34264
_GEOKEYS, _GEO_DOUBLES, _GEO_ASCII = 34735, 34736, 34737

# Claves GeoKey.
_MODELO, _TIPO_RASTER, _GEOGRAFICO, _DATUM = 1024, 1025, 2048, 2050
_PROYECTADO, _TRANSFORMACION_PROY = 3072, 3075
_LON_ORIGEN, _FALSO_ESTE, _FALSO_NORTE, _ESCALA_ORIGEN = 3080, 3082, 3083, 3092
_DEFINIDO_POR_USUARIO = 32767

# Tipo TIFF -> (formato struct, tamaño).
_TIPOS = {1: ("B", 1), 2: ("s", 1), 3: ("H", 2), 4: ("I", 4), 5: ("II", 8), 6: ("b", 1),
          7: ("B", 1), 8: ("h", 2), 9: ("i", 4), 10: ("ii", 8), 11: ("f", 4), 12: ("d", 8),
          16: ("Q", 8), 17: ("q", 8), 18: ("Q", 8)}

#: Tope de valores que se leen por etiqueta. Un archivo hostil puede declarar
#: un recuento de miles de millones; aquí no se reserva memoria por eso.
_MAX_VALORES = 200_000
_METROS_POR_GRADO = 111_320.0


class _TiffIlegible(Exception):
    pass


@dataclass
class _Ifd:
    etiquetas: dict[int, tuple]


def _leer_ifd(f, orden: str, bigtiff: bool) -> _Ifd:
    f.seek(0)
    cabecera = f.read(16)
    if bigtiff:
        desplazamiento = struct.unpack(orden + "Q", cabecera[8:16])[0]
        formato_n, tam_n, tam_entrada, tam_valor = "Q", 8, 20, 8
    else:
        desplazamiento = struct.unpack(orden + "I", cabecera[4:8])[0]
        formato_n, tam_n, tam_entrada, tam_valor = "H", 2, 12, 4

    f.seek(desplazamiento)
    bruto = f.read(tam_n)
    if len(bruto) != tam_n:
        raise _TiffIlegible("IFD truncado")
    entradas = struct.unpack(orden + formato_n, bruto)[0]
    if entradas > 4096:
        raise _TiffIlegible("IFD con demasiadas entradas")

    etiquetas: dict[int, tuple] = {}
    for _ in range(entradas):
        entrada = f.read(tam_entrada)
        if len(entrada) != tam_entrada:
            raise _TiffIlegible("entrada de IFD truncada")
        if bigtiff:
            etiqueta, tipo, cuenta = struct.unpack(orden + "HHQ", entrada[:12])
            campo = entrada[12:20]
        else:
            etiqueta, tipo, cuenta = struct.unpack(orden + "HHI", entrada[:8])
            campo = entrada[8:12]
        if tipo not in _TIPOS or cuenta == 0:
            continue
        fmt, tam = _TIPOS[tipo]
        cuenta_leida = min(cuenta, _MAX_VALORES)
        tam_total = tam * cuenta_leida
        posicion = f.tell()
        if tam * cuenta <= tam_valor:
            datos = campo[:tam_total]
        else:
            f.seek(struct.unpack(orden + ("Q" if bigtiff else "I"), campo)[0])
            datos = f.read(tam_total)
            f.seek(posicion)
        if len(datos) < tam_total:
            continue
        if tipo == 2:
            etiquetas[etiqueta] = (datos.split(b"\x00", 1)[0].decode("latin-1"),)
        elif tipo in (5, 10):
            pares = struct.unpack(orden + fmt * cuenta_leida, datos)
            etiquetas[etiqueta] = tuple(pares[i] / pares[i + 1] if pares[i + 1] else 0.0
                                        for i in range(0, len(pares), 2))
        else:
            etiquetas[etiqueta] = struct.unpack(orden + fmt[0] * cuenta_leida, datos)
    return _Ifd(etiquetas)


def _geokeys(ifd: _Ifd) -> dict[int, object]:
    directorio = ifd.etiquetas.get(_GEOKEYS)
    if not directorio or len(directorio) < 4:
        return {}
    dobles = ifd.etiquetas.get(_GEO_DOUBLES, ())
    texto = (ifd.etiquetas.get(_GEO_ASCII) or ("",))[0]
    claves: dict[int, object] = {}
    for i in range(directorio[3]):
        base = 4 + i * 4
        if base + 3 >= len(directorio):
            break
        clave, ubicacion, cuenta, valor = directorio[base:base + 4]
        if ubicacion == 0:
            claves[clave] = valor
        elif ubicacion == _GEO_DOUBLES:
            claves[clave] = dobles[valor] if valor < len(dobles) else None
        elif ubicacion == _GEO_ASCII:
            claves[clave] = texto[valor:valor + cuenta].rstrip("|")
    return claves


def _tipo_dato(bits: int, formato: int) -> TipoDato:
    if formato == 3:
        return {32: TipoDato.FLOAT32, 64: TipoDato.FLOAT64}.get(bits, TipoDato.DESCONOCIDO)
    if formato == 2:
        return {16: TipoDato.INT16, 32: TipoDato.INT32}.get(bits, TipoDato.DESCONOCIDO)
    return {8: TipoDato.BYTE, 16: TipoDato.UINT16, 32: TipoDato.UINT32}.get(bits, TipoDato.DESCONOCIDO)


def _epsg_utm_definido_por_usuario(claves: dict[int, object]) -> int | None:
    """Un CRS «definido por el usuario» que en realidad es UTM sobre WGS84.

    Algunos programas de fotogrametría escriben los parámetros sueltos en vez
    del código. GeoTools los identificaba con una búsqueda exhaustiva; aquí se
    reconoce el caso que importa en el Perú (UTM WGS84) y el resto se declara
    no resoluble.
    """
    if claves.get(_TRANSFORMACION_PROY) != 1:  # Transversa de Mercator
        return None
    if claves.get(_GEOGRAFICO) not in (4326, None) and claves.get(_DATUM) not in (6326, None):
        return None
    lon0, k0 = claves.get(_LON_ORIGEN), claves.get(_ESCALA_ORIGEN)
    fe, fn = claves.get(_FALSO_ESTE), claves.get(_FALSO_NORTE)
    if not all(isinstance(v, (int, float)) for v in (lon0, k0, fe, fn)):
        return None
    zona = round((lon0 + 183) / 6)
    if not (1 <= zona <= 60 and abs(lon0 - (zona * 6 - 183)) < 1e-6
            and abs(k0 - 0.9996) < 1e-9 and abs(fe - 500_000) < 1e-3):
        return None
    if abs(fn) < 1e-3:
        return 32600 + zona
    if abs(fn - 10_000_000) < 1e-3:
        return 32700 + zona
    return None


def _resolver_epsg(claves: dict[int, object]) -> int | None:
    modelo = claves.get(_MODELO)
    codigo = claves.get(_PROYECTADO) if modelo != 2 else None
    if not codigo or codigo == _DEFINIDO_POR_USUARIO:
        codigo = claves.get(_GEOGRAFICO) if modelo == 2 or not codigo else codigo
    if isinstance(codigo, int) and codigo not in (0, _DEFINIDO_POR_USUARIO):
        try:
            CRS.from_epsg(codigo)
            return codigo
        except CRSError:
            return None
    return _epsg_utm_definido_por_usuario(claves)


def _esquinas_nativas(ifd: _Ifd, ancho: int, alto: int, pixel_es_punto: bool):
    desfase = -0.5 if pixel_es_punto else 0.0
    transformacion = ifd.etiquetas.get(_TRANSFORMACION)
    if transformacion and len(transformacion) >= 8:
        a, b, _, d, e, f_, _, h = transformacion[:8]

        def a_modelo(i: float, j: float) -> tuple[float, float]:
            i, j = i + desfase, j + desfase
            return a * i + b * j + d, e * i + f_ * j + h
    else:
        escala = ifd.etiquetas.get(_ESCALA)
        anclaje = ifd.etiquetas.get(_PUNTO_DE_ANCLAJE)
        if not escala or not anclaje or len(anclaje) < 6 or len(escala) < 2:
            return None
        sx, sy = escala[0], escala[1]
        i0, j0, x0, y0 = anclaje[0], anclaje[1], anclaje[3], anclaje[4]

        def a_modelo(i: float, j: float) -> tuple[float, float]:
            return x0 + (i + desfase - i0) * sx, y0 - (j + desfase - j0) * sy

    # Bordes densificados: una envolvente UTM reproyectada no es un rectángulo
    # en grados, y con solo cuatro esquinas se quedaría corta por los lados.
    pasos = 20
    puntos = []
    for k in range(pasos + 1):
        t = k / pasos
        puntos += [a_modelo(t * ancho, 0), a_modelo(t * ancho, alto),
                   a_modelo(0, t * alto), a_modelo(ancho, t * alto)]
    return puntos


def _envolvente_wgs84(puntos, epsg: int) -> Extension | None:
    try:
        if epsg == 4326:
            xs, ys = [p[0] for p in puntos], [p[1] for p in puntos]
        else:
            transformador = Transformer.from_crs(epsg, 4326, always_xy=True)
            xs, ys = transformador.transform([p[0] for p in puntos], [p[1] for p in puntos])
        xs = [x for x in xs if x == x and abs(x) != float("inf")]
        ys = [y for y in ys if y == y and abs(y) != float("inf")]
        if not xs or not ys:
            return None
        return Extension.en_wgs84(min(xs), min(ys), max(xs), max(ys))
    except Exception as exc:  # noqa: BLE001 — cualquier fallo de proyección = no coherente
        log.warning("No se pudo reproyectar la envolvente del GeoTIFF a WGS84: %s", exc)
        return None


def _resolucion_cm(extension: Extension | None, ancho_px: int) -> Decimal | None:
    if extension is None or ancho_px <= 0:
        return None
    metros_por_pixel = extension.anchura * _METROS_POR_GRADO / ancho_px
    if not metros_por_pixel > 0:
        return None
    return Decimal(repr(metros_por_pixel * 100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class InspectorGeoTiffEncabezado:
    """Implementa `InspectorGeoTiff`."""

    def inspeccionar(self, archivo: Path) -> MetadatosGeoTiff:
        try:
            with archivo.open("rb") as f:
                cabecera = f.read(4)
                if cabecera[:2] == b"II":
                    orden = "<"
                elif cabecera[:2] == b"MM":
                    orden = ">"
                else:
                    raise _TiffIlegible("sin marca de orden de bytes")
                magico = struct.unpack(orden + "H", cabecera[2:4])[0]
                if magico not in (42, 43):
                    raise _TiffIlegible("número mágico desconocido")
                ifd = _leer_ifd(f, orden, magico == 43)
        except (_TiffIlegible, struct.error, OSError) as exc:
            log.warning("No se pudo leer el archivo %s como TIFF: %s", archivo.name, exc)
            raise CargaRechazada(
                "El archivo no se pudo leer como GeoTIFF: puede estar dañado, incompleto o "
                "comprimido con un método no soportado.") from exc

        e = ifd.etiquetas
        ancho = int((e.get(_ANCHO) or (0,))[0])
        alto = int((e.get(_ALTO) or (0,))[0])
        muestras = int((e.get(_MUESTRAS) or (1,))[0])
        bits = int((e.get(_BITS) or (1,))[0])
        formato = int((e.get(_FORMATO_MUESTRA) or (1,))[0])
        paleta = (e.get(_FOTOMETRIA) or (None,))[0] == 3
        if paleta:
            # Una imagen con paleta se COMPONE en color: GeoServer expone sus
            # índices como una sola banda, y así la trata la política.
            muestras = 1
        nombres = nombres_de_bandas(muestras, paleta)
        tipo = _tipo_dato(bits, formato)

        claves = _geokeys(ifd)
        tiene_georreferencia = bool(claves) or _ESCALA in e or _TRANSFORMACION in e
        if not tiene_georreferencia or not claves:
            return MetadatosGeoTiff(EstadoSrc.AUSENTE, None, None, ancho, alto, nombres, None,
                                    tipo, paleta)

        epsg = _resolver_epsg(claves)
        if epsg is None:
            return MetadatosGeoTiff(EstadoSrc.NO_RESOLUBLE, None, None, ancho, alto, nombres,
                                    None, tipo, paleta)

        esquinas = _esquinas_nativas(ifd, ancho, alto, claves.get(_TIPO_RASTER) == 2)
        extension = _envolvente_wgs84(esquinas, epsg) if esquinas else None
        return MetadatosGeoTiff(EstadoSrc.DECLARADO, epsg, extension, ancho, alto, nombres,
                                _resolucion_cm(extension, ancho), tipo, paleta)
