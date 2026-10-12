"""KMZ → WorldImage: descompresión segura, lectura del KML y composición del mosaico.

Un KMZ es un ZIP con XML dentro, y por tanto puede ser tres ataques a la vez:
  · Zip Slip: una entrada `../../algo` que escribe fuera del directorio.
    → cada ruta se resuelve y se exige que quede dentro de la raíz.
  · Bomba de descompresión: kilobytes que se expanden a gigabytes.
    → tope de entradas y tope de bytes REALMENTE escritos (no los declarados
      por la entrada, que los escribe quien creó el archivo).
  · XXE: un DOCTYPE con entidades externas en el KML.
    → defusedxml, que rechaza DTD y entidades.
Además, un `<href>` remoto se rechaza: el servidor no descarga nada (anti-SSRF).
"""

from __future__ import annotations

import logging
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from urllib.parse import unquote
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as XmlSeguro
from defusedxml.common import DefusedXmlException
from PIL import Image

from geoportal.compartido.domain.vo import Extension, SlugCapa
from geoportal.contextos.cargas.application.puertos import RasterConvertido
from geoportal.contextos.cargas.domain.vo import (
    CargaRechazada,
    EstadoSrc,
    MetadatosGeoTiff,
    RecuadroGeografico,
    WorldFile,
    nombres_de_bandas_rgba,
)

log = logging.getLogger(__name__)

IMAGENES_ADMITIDAS = ("png", "jpg", "jpeg", "gif", "tif", "tiff")
_EXTENSION_WORLD_FILE = {"png": "pgw", "jpg": "jgw", "jpeg": "jgw", "gif": "gfw",
                         "tif": "tfw", "tiff": "tfw"}
_PRJ_WGS84 = (
    'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563,'
    'AUTHORITY["EPSG","7030"]],AUTHORITY["EPSG","6326"]],'
    'PRIMEM["Greenwich",0,AUTHORITY["EPSG","8901"]],'
    'UNIT["degree",0.0174532925199433,AUTHORITY["EPSG","9122"]],'
    'AUTHORITY["EPSG","4326"]]')
_TOLERANCIA_DE_NIVEL = 1.5
_METROS_POR_GRADO = 111_320.0
_BLOQUE = 64 * 1024


def _extension(nombre: str) -> str:
    punto = nombre.rfind(".")
    return "" if punto < 0 else nombre[punto + 1:].lower()


def _local(etiqueta: str) -> str:
    """Nombre sin espacio de nombres: `{http://www.opengis.net/kml/2.2}href` → `href`."""
    return etiqueta.rsplit("}", 1)[-1]


def _descendientes(elemento: Element, nombre: str) -> list[Element]:
    return [e for e in elemento.iter() if _local(e.tag) == nombre]


def _texto(elemento: Element, nombre: str) -> str | None:
    encontrados = _descendientes(elemento, nombre)
    if not encontrados:
        return None
    return (encontrados[0].text or "").strip()


@dataclass(frozen=True)
class Superposicion:
    imagen: Path
    recuadro: RecuadroGeografico


def borrar_recursivo(directorio: Path) -> None:
    shutil.rmtree(directorio, ignore_errors=True)


class LectorKmz:
    def __init__(self, max_entradas: int, max_bytes_descomprimidos: int) -> None:
        self.max_entradas = max_entradas
        self.max_bytes = max_bytes_descomprimidos

    def leer(self, kmz: Path, destino: Path) -> list[Superposicion]:
        try:
            destino.mkdir(parents=True, exist_ok=True)
            raiz = destino.resolve()
            self._descomprimir(kmz, raiz)
            encontradas = self._superposiciones(self._localizar_kmls(raiz))
            unica = len(encontradas) == 1
            por_imagen: dict[Path, Superposicion] = {}
            for elemento, directorio in encontradas:
                recuadro = self._leer_lat_lon_box(elemento)
                imagen = self._localizar_imagen(elemento, directorio, raiz, unica)
                por_imagen.setdefault(imagen, Superposicion(imagen, recuadro))
            return list(por_imagen.values())
        except OSError as exc:
            log.warning("No se pudo leer el KMZ %s: %s", kmz.name, exc)
            raise CargaRechazada("El archivo no se pudo abrir como KMZ: puede estar dañado, "
                                 "incompleto o comprimido con un método no soportado.") from exc

    def _descomprimir(self, kmz: Path, raiz: Path) -> None:
        total = 0
        try:
            with zipfile.ZipFile(kmz) as zip_:
                for n, entrada in enumerate(zip_.infolist(), start=1):
                    if n > self.max_entradas:
                        raise CargaRechazada(
                            f"El KMZ contiene más de {self.max_entradas} elementos. Un ortomosaico "
                            "exportado a Google Earth trae unos pocos archivos; un número así "
                            "indica que no es lo que se espera.")
                    salida = (raiz / entrada.filename).resolve()
                    if not salida.is_relative_to(raiz):
                        raise CargaRechazada(
                            "El KMZ contiene una ruta que escapa del directorio de extracción. "
                            "El archivo no es un KMZ legítimo.")
                    if entrada.is_dir():
                        salida.mkdir(parents=True, exist_ok=True)
                        continue
                    salida.parent.mkdir(parents=True, exist_ok=True)
                    with zip_.open(entrada) as origen, salida.open("wb") as destino:
                        while bloque := origen.read(_BLOQUE):
                            total += len(bloque)
                            if total > self.max_bytes:
                                raise CargaRechazada(
                                    "El contenido descomprimido del KMZ supera el máximo admitido "
                                    f"de {self.max_bytes // (1024 * 1024)} MB.")
                            destino.write(bloque)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError) as exc:
            raise CargaRechazada("El archivo no es un KMZ válido: no se pudo abrir como archivo "
                                 "comprimido.") from exc

    @staticmethod
    def _localizar_kmls(raiz: Path) -> list[Path]:
        kmls = [p for p in raiz.rglob("*") if p.is_file() and _extension(p.name) == "kml"]
        if not kmls:
            raise CargaRechazada("El archivo comprimido no contiene ningún .kml, así que no es un KMZ.")
        return sorted(kmls, key=lambda p: (p.name.lower() != "doc.kml",
                                           len(p.relative_to(raiz).parts), str(p)))

    @staticmethod
    def _superposiciones(kmls: list[Path]) -> list[tuple[Element, Path]]:
        todas: list[tuple[Element, Path]] = []
        for kml in kmls:
            try:
                raiz_xml = XmlSeguro.parse(str(kml), forbid_dtd=True).getroot()
            except (DefusedXmlException, XmlSeguro.ParseError) as exc:
                raise CargaRechazada("El KML que hay dentro del KMZ no es XML válido y no se pudo "
                                     "interpretar.") from exc
            todas += [(e, kml.parent) for e in _descendientes(raiz_xml, "GroundOverlay")]
        if not todas:
            raise CargaRechazada(
                "El KMZ no contiene ninguna superposición de imagen (<GroundOverlay>). Solo se "
                "admiten los KMZ que llevan dentro un ortomosaico georreferenciado, como los que "
                "exporta el software de dron hacia Google Earth; los KMZ puramente vectoriales "
                "(puntos, líneas o polígonos) todavía no están soportados.")
        return todas

    @staticmethod
    def _leer_lat_lon_box(superposicion: Element) -> RecuadroGeografico:
        cajas = _descendientes(superposicion, "LatLonBox")
        if not cajas:
            raise CargaRechazada(
                "La superposición del KMZ no declara <LatLonBox>, así que no hay forma de saber "
                "dónde va colocada la imagen. No se admiten superposiciones definidas con "
                "<gx:LatLonQuad>.")
        caja = cajas[0]
        rotacion = _texto(caja, "rotation")
        try:
            rotacion_valor = float(rotacion) if rotacion else 0.0
        except ValueError:
            rotacion_valor = 0.0
        if rotacion_valor != 0.0:
            raise CargaRechazada(
                f"El <LatLonBox> del KMZ declara una rotación de {rotacion_valor} grados, y solo se "
                "admiten superposiciones sin rotar. Vuelva a exportar el ortomosaico sin rotación.")

        def numero(nombre: str) -> float:
            valor = _texto(caja, nombre)
            if not valor:
                raise CargaRechazada(f"El <LatLonBox> del KMZ no declara <{nombre}>, y sin ese "
                                     "límite no se puede situar la ortofoto.")
            try:
                return float(valor)
            except ValueError:
                raise CargaRechazada(
                    f"El valor de <{nombre}> en el KMZ no es un número: {valor}") from None

        return RecuadroGeografico(numero("north"), numero("south"), numero("east"), numero("west"))

    def _localizar_imagen(self, superposicion: Element, directorio_kml: Path, raiz: Path,
                          unica: bool) -> Path:
        href = _texto(superposicion, "href")
        if not href:
            raise CargaRechazada(
                "La superposición del KMZ no declara <Icon><href> con la imagen del ortomosaico.")
        if re.match(r"(?i)^[a-z][a-z0-9+.-]*://", href):
            raise CargaRechazada("La superposición del KMZ apunta a una imagen alojada fuera del "
                                 "archivo. El KMZ debe traer su imagen dentro.")
        imagen = self._resolver_dentro(raiz, directorio_kml, href)
        if imagen is None and directorio_kml != raiz:
            imagen = self._resolver_dentro(raiz, raiz, href)
        if imagen is None:
            if not unica:
                raise CargaRechazada(
                    "No se encontró dentro del KMZ la imagen de una de sus superposiciones: el "
                    "archivo está incompleto. Vuelva a exportarlo.")
            imagen = self._unica_imagen(raiz)
        extension = _extension(imagen.name)
        if extension not in IMAGENES_ADMITIDAS:
            raise CargaRechazada(
                f"La imagen que contiene el KMZ está en un formato no admitido (.{extension}). "
                f"Formatos válidos: {', '.join(IMAGENES_ADMITIDAS)}.")
        return imagen

    @staticmethod
    def _resolver_dentro(raiz: Path, base: Path, relativa: str) -> Path | None:
        for candidata in dict.fromkeys((relativa, unquote(relativa))):
            try:
                resuelta = (base / candidata).resolve()
            except (OSError, ValueError):
                continue
            if resuelta.is_relative_to(raiz) and resuelta.is_file():
                return resuelta
        return None

    @staticmethod
    def _unica_imagen(raiz: Path) -> Path:
        imagenes = [p for p in raiz.rglob("*")
                    if p.is_file() and _extension(p.name) in IMAGENES_ADMITIDAS]
        if len(imagenes) != 1:
            raise CargaRechazada(
                "No se pudo localizar dentro del KMZ la imagen que declara la superposición "
                f"({len(imagenes)} imágenes candidatas).")
        return imagenes[0]


@dataclass(frozen=True)
class Cabecera:
    ancho: int
    alto: int
    componentes: int

    @property
    def pixeles(self) -> int:
        return self.ancho * self.alto


_COMPONENTES = {"1": 1, "L": 1, "I": 1, "F": 1, "I;16": 1, "LA": 2, "RGB": 3, "YCbCr": 3,
                "CMYK": 4, "RGBA": 4, "RGBa": 4}


def leer_cabecera(imagen: Path) -> Cabecera:
    """Dimensiones y componentes SIN decodificar: `Image.open` es perezoso."""
    try:
        with Image.open(imagen) as abierta:
            ancho, alto = abierta.size
            if abierta.mode == "P":
                componentes = 4 if "transparency" in abierta.info else 3
            else:
                componentes = _COMPONENTES.get(abierta.mode, len(abierta.getbands()))
            return Cabecera(ancho, alto, componentes)
    except (OSError, Image.DecompressionBombError) as exc:
        raise CargaRechazada("La imagen que contiene el KMZ está en un formato que no se sabe "
                             "decodificar.") from exc


@dataclass(frozen=True)
class Mosaico:
    imagen: Path
    recuadro: RecuadroGeografico
    ancho_px: int
    alto_px: int
    teselas_usadas: int
    teselas_descartadas: int


class CompositorDeMosaico:
    """Une las teselas del nivel de detalle más fino en un lienzo RGBA.

    Una super-overlay trae además vistas previas de menor resolución para Google
    Earth; mezclarlas emborronaría el mosaico, así que se descartan.
    """

    def __init__(self, megapixeles_maximos: int) -> None:
        self.megapixeles_maximos = megapixeles_maximos

    def componer(self, superposiciones: list[Superposicion], directorio: Path) -> Mosaico:
        maximos = self.megapixeles_maximos * 1_000_000
        teselas = []
        for s in superposiciones:
            cabecera = leer_cabecera(s.imagen)
            if cabecera.ancho <= 0 or cabecera.alto <= 0:
                raise CargaRechazada("Una de las teselas del KMZ no declara unas dimensiones "
                                     "válidas: el archivo puede estar dañado.")
            if cabecera.pixeles > maximos:
                raise CargaRechazada(
                    f"Una de las teselas del KMZ declara {cabecera.pixeles // 1_000_000} megapíxeles, "
                    f"más de lo que se puede componer ({self.megapixeles_maximos}). Exporte el "
                    "ortomosaico como GeoTIFF.")
            teselas.append((s, s.recuadro.ancho_grados / cabecera.ancho,
                            s.recuadro.alto_grados / cabecera.alto))

        res_x = min(t[1] for t in teselas)
        res_y = min(t[2] for t in teselas)
        nivel = [t for t in teselas
                 if t[1] <= res_x * _TOLERANCIA_DE_NIVEL and t[2] <= res_y * _TOLERANCIA_DE_NIVEL]
        oeste = min(t[0].recuadro.oeste for t in nivel)
        este = max(t[0].recuadro.este for t in nivel)
        sur = min(t[0].recuadro.sur for t in nivel)
        norte = max(t[0].recuadro.norte for t in nivel)
        ancho = max(1, round((este - oeste) / res_x))
        alto = max(1, round((norte - sur) / res_y))
        if ancho * alto > maximos:
            raise CargaRechazada(
                f"El KMZ trae el ortomosaico partido en {len(nivel)} teselas que, unidas, formarían "
                f"una imagen de {ancho * alto // 1_000_000} megapíxeles; el máximo que se compone es "
                f"{self.megapixeles_maximos}. Exporte el ortomosaico como GeoTIFF, que no necesita "
                "componerse.")

        lienzo = Image.new("RGBA", (ancho, alto), (0, 0, 0, 0))
        try:
            for superposicion, _, _ in nivel:
                r = superposicion.recuadro
                x0 = round((r.oeste - oeste) / res_x)
                x1 = round((r.este - oeste) / res_x)
                y0 = round((norte - r.norte) / res_y)
                y1 = round((norte - r.sur) / res_y)
                try:
                    with Image.open(superposicion.imagen) as tesela:
                        capa = tesela.convert("RGBA").resize(
                            (max(1, x1 - x0), max(1, y1 - y0)), Image.Resampling.BILINEAR)
                except (OSError, Image.DecompressionBombError) as exc:
                    raise CargaRechazada("Una de las teselas del KMZ no se pudo decodificar: el "
                                         "archivo puede estar dañado.") from exc
                # Recorte a los bordes del lienzo: el redondeo puede desbordar un píxel.
                capa = capa.crop((0, 0, min(capa.width, ancho - x0), min(capa.height, alto - y0)))
                lienzo.alpha_composite(capa, dest=(max(0, x0), max(0, y0)))
            directorio.mkdir(parents=True, exist_ok=True)
            salida = directorio / "mosaico.tif"
            lienzo.save(salida, format="TIFF", compression="tiff_deflate")
        finally:
            lienzo.close()
        return Mosaico(salida, RecuadroGeografico(norte, sur, este, oeste), ancho, alto,
                       len(nivel), len(teselas) - len(nivel))


@dataclass(frozen=True)
class PaqueteWorldImage:
    zip: Path
    ancho_px: int
    alto_px: int
    bandas: int


def empaquetar_world_image(imagen: Path, recuadro: RecuadroGeografico, nombre_base: str,
                           directorio: Path) -> PaqueteWorldImage:
    """Imagen + world file + .prj en un ZIP: el formato WorldImage de GeoServer."""
    extension = _extension(imagen.name)
    extension_wf = _EXTENSION_WORLD_FILE.get(extension)
    if extension_wf is None:
        raise CargaRechazada(f"No se puede georreferenciar una imagen .{extension}. Formatos "
                             f"válidos: {', '.join(_EXTENSION_WORLD_FILE)}.")
    cabecera = leer_cabecera(imagen)
    world_file = WorldFile.para_superposicion(recuadro, cabecera.ancho, cabecera.alto)
    destino = directorio / f"{nombre_base}-worldimage.zip"
    destino.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destino, "w", compression=zipfile.ZIP_DEFLATED) as zip_:
        zip_.write(imagen, f"{nombre_base}.{extension}")
        zip_.writestr(f"{nombre_base}.{extension_wf}", world_file.contenido())
        zip_.writestr(f"{nombre_base}.prj", _PRJ_WGS84)
    return PaqueteWorldImage(destino, cabecera.ancho, cabecera.alto, cabecera.componentes)


def _resolucion_cm(recuadro: RecuadroGeografico, ancho_px: int) -> Decimal | None:
    if ancho_px <= 0:
        return None
    metros = recuadro.ancho_grados * _METROS_POR_GRADO / ancho_px
    if not metros > 0:
        return None
    return Decimal(repr(metros * 100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class ConversorKmzAWorldImage:
    """Implementa `ConversorKmz`."""

    def __init__(self, lector: LectorKmz, compositor: CompositorDeMosaico) -> None:
        self._lector = lector
        self._compositor = compositor

    def convertir(self, kmz: Path, slug: SlugCapa) -> RasterConvertido:
        # Carpeta temporal del sistema: la conversión no deja nada en el backend.
        temporal = Path(tempfile.mkdtemp(prefix=f"geoportal-kmz-{slug.valor}-"))
        completado = False
        try:
            superposiciones = self._lector.leer(kmz, temporal)
            imagen, recuadro = superposiciones[0].imagen, superposiciones[0].recuadro
            avisos: list[str] = []
            if len(superposiciones) > 1:
                mosaico = self._compositor.componer(superposiciones, temporal / "mosaico")
                imagen, recuadro = mosaico.imagen, mosaico.recuadro
                avisos.append(_aviso_de_mosaico(mosaico))
            paquete = empaquetar_world_image(imagen, recuadro, slug.valor, temporal)
            metadatos = MetadatosGeoTiff(
                EstadoSrc.DECLARADO, 4326,
                Extension.en_wgs84(recuadro.oeste, recuadro.sur, recuadro.este, recuadro.norte),
                paquete.ancho_px, paquete.alto_px, nombres_de_bandas_rgba(paquete.bandas),
                _resolucion_cm(recuadro, paquete.ancho_px))
            completado = True
            return RasterConvertido(paquete.zip, metadatos, avisos, temporal, borrar_recursivo)
        finally:
            if not completado:
                borrar_recursivo(temporal)


def _aviso_de_mosaico(m: Mosaico) -> str:
    aviso = (f"El KMZ traía el ortomosaico partido en {m.teselas_usadas} teselas; se unieron en una "
             f"sola imagen de {m.ancho_px} × {m.alto_px} píxeles.")
    if m.teselas_descartadas == 1:
        aviso += (" Se descartó 1 tesela de menor resolución: es la vista previa que el KMZ "
                  "incluye para Google Earth.")
    elif m.teselas_descartadas > 1:
        aviso += (f" Se descartaron {m.teselas_descartadas} teselas de menor resolución: son las "
                  "vistas previas que el KMZ incluye para Google Earth.")
    return aviso
