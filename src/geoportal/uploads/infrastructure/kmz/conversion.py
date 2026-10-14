"""KMZ → WorldImage: safe decompression, KML reading and mosaic composition.

A KMZ is a ZIP with XML inside, and so it can be three attacks at once:
  · Zip Slip: an entry `../../something` that writes outside the directory.
    → every path is resolved and required to stay inside the root.
  · Decompression bomb: kilobytes that expand to gigabytes.
    → cap on entries and cap on the bytes REALLY written (not the ones declared
      by the entry, which are written by whoever created the file).
  · XXE: a DOCTYPE with external entities in the KML.
    → defusedxml, which rejects DTDs and entities.
Besides, a remote `<href>` is rejected: the server downloads nothing (anti-SSRF).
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

from defusedxml import ElementTree as SafeXml
from defusedxml.common import DefusedXmlException
from PIL import Image

from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import Extent, LayerSlug
from geoportal.uploads.application.outbound_services import ConvertedRaster
from geoportal.uploads.domain.exceptions import UploadRejected
from geoportal.uploads.domain.model.value_objects import (
    CrsStatus,
    GeographicBox,
    GeoTiffMetadata,
    WorldFile,
    rgba_band_names,
)

log = logging.getLogger(__name__)

SUPPORTED_IMAGES = ("png", "jpg", "jpeg", "gif", "tif", "tiff")
_WORLD_FILE_EXTENSION = {"png": "pgw", "jpg": "jgw", "jpeg": "jgw", "gif": "gfw",
                         "tif": "tfw", "tiff": "tfw"}
_WGS84_PRJ = (
    'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563,'
    'AUTHORITY["EPSG","7030"]],AUTHORITY["EPSG","6326"]],'
    'PRIMEM["Greenwich",0,AUTHORITY["EPSG","8901"]],'
    'UNIT["degree",0.0174532925199433,AUTHORITY["EPSG","9122"]],'
    'AUTHORITY["EPSG","4326"]]')
_LEVEL_TOLERANCE = 1.5
_METRES_PER_DEGREE = 111_320.0
_BLOCK = 64 * 1024


def _extension(name: str) -> str:
    dot = name.rfind(".")
    return "" if dot < 0 else name[dot + 1:].lower()


def _local(tag: str) -> str:
    """Name without namespace: `{http://www.opengis.net/kml/2.2}href` → `href`."""
    return tag.rsplit("}", 1)[-1]


def _descendants(element: Element, name: str) -> list[Element]:
    return [e for e in element.iter() if _local(e.tag) == name]


def _text(element: Element, name: str) -> str | None:
    found = _descendants(element, name)
    if not found:
        return None
    return (found[0].text or "").strip()


@dataclass(frozen=True)
class Overlay:
    image: Path
    box: GeographicBox


def delete_recursively(directory: Path) -> None:
    shutil.rmtree(directory, ignore_errors=True)


class KmzReader:
    def __init__(self, max_entries: int, max_uncompressed_bytes: int) -> None:
        self.max_entries = max_entries
        self.max_bytes = max_uncompressed_bytes

    def read(self, kmz: Path, target: Path) -> list[Overlay]:
        try:
            target.mkdir(parents=True, exist_ok=True)
            root = target.resolve()
            self._decompress(kmz, root)
            found = self._overlays(self._locate_kmls(root))
            single = len(found) == 1
            by_image: dict[Path, Overlay] = {}
            for element, directory in found:
                box = self._read_lat_lon_box(element)
                image = self._locate_image(element, directory, root, single)
                by_image.setdefault(image, Overlay(image, box))
            return list(by_image.values())
        except OSError as exc:
            log.warning("KMZ %s could not be read: %s", kmz.name, exc)
            raise UploadRejected("kmz.unreadable") from exc

    def _decompress(self, kmz: Path, root: Path) -> None:
        total = 0
        try:
            with zipfile.ZipFile(kmz) as archive:
                for n, entry in enumerate(archive.infolist(), start=1):
                    if n > self.max_entries:
                        raise UploadRejected("kmz.too-many-entries", maximum=self.max_entries)
                    output = (root / entry.filename).resolve()
                    if not output.is_relative_to(root):
                        raise UploadRejected("kmz.zip-slip")
                    if entry.is_dir():
                        output.mkdir(parents=True, exist_ok=True)
                        continue
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(entry) as source, output.open("wb") as destination:
                        while block := source.read(_BLOCK):
                            total += len(block)
                            if total > self.max_bytes:
                                raise UploadRejected("kmz.too-large-uncompressed",
                                                     max_mb=self.max_bytes // (1024 * 1024))
                            destination.write(block)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError) as exc:
            raise UploadRejected("kmz.not-a-zip") from exc

    @staticmethod
    def _locate_kmls(root: Path) -> list[Path]:
        kmls = [p for p in root.rglob("*") if p.is_file() and _extension(p.name) == "kml"]
        if not kmls:
            raise UploadRejected("kmz.no-kml")
        return sorted(kmls, key=lambda p: (p.name.lower() != "doc.kml",
                                           len(p.relative_to(root).parts), str(p)))

    @staticmethod
    def _overlays(kmls: list[Path]) -> list[tuple[Element, Path]]:
        everything: list[tuple[Element, Path]] = []
        for kml in kmls:
            try:
                xml_root = SafeXml.parse(str(kml), forbid_dtd=True).getroot()
            except (DefusedXmlException, SafeXml.ParseError) as exc:
                raise UploadRejected("kmz.invalid-xml") from exc
            everything += [(e, kml.parent) for e in _descendants(xml_root, "GroundOverlay")]
        if not everything:
            raise UploadRejected("kmz.no-ground-overlay")
        return everything

    @staticmethod
    def _read_lat_lon_box(overlay: Element) -> GeographicBox:
        boxes = _descendants(overlay, "LatLonBox")
        if not boxes:
            raise UploadRejected("kmz.no-latlonbox")
        box = boxes[0]
        rotation = _text(box, "rotation")
        try:
            rotation_value = float(rotation) if rotation else 0.0
        except ValueError:
            rotation_value = 0.0
        if rotation_value != 0.0:
            raise UploadRejected("kmz.rotated", rotation=rotation_value)

        def number(name: str) -> float:
            value = _text(box, name)
            if not value:
                raise UploadRejected("kmz.missing-bound", bound=name)
            try:
                return float(value)
            except ValueError:
                raise UploadRejected("kmz.bound-not-number", bound=name, value=value) from None

        return GeographicBox(number("north"), number("south"), number("east"), number("west"))

    def _locate_image(self, overlay: Element, kml_directory: Path, root: Path,
                      single: bool) -> Path:
        href = _text(overlay, "href")
        if not href:
            raise UploadRejected("kmz.no-href")
        if re.match(r"(?i)^[a-z][a-z0-9+.-]*://", href):
            raise UploadRejected("kmz.remote-image")
        image = self._resolve_inside(root, kml_directory, href)
        if image is None and kml_directory != root:
            image = self._resolve_inside(root, root, href)
        if image is None:
            if not single:
                raise UploadRejected("kmz.image-missing")
            image = self._only_image(root)
        extension = _extension(image.name)
        if extension not in SUPPORTED_IMAGES:
            raise UploadRejected("kmz.unsupported-image-format", extension=extension,
                                 formats=", ".join(SUPPORTED_IMAGES))
        return image

    @staticmethod
    def _resolve_inside(root: Path, base: Path, relative: str) -> Path | None:
        for candidate in dict.fromkeys((relative, unquote(relative))):
            try:
                resolved = (base / candidate).resolve()
            except (OSError, ValueError):
                continue
            if resolved.is_relative_to(root) and resolved.is_file():
                return resolved
        return None

    @staticmethod
    def _only_image(root: Path) -> Path:
        images = [p for p in root.rglob("*")
                  if p.is_file() and _extension(p.name) in SUPPORTED_IMAGES]
        if len(images) != 1:
            raise UploadRejected("kmz.image-not-found", candidates=len(images))
        return images[0]


@dataclass(frozen=True)
class ImageHeader:
    width: int
    height: int
    components: int

    @property
    def pixels(self) -> int:
        return self.width * self.height


_COMPONENTS = {"1": 1, "L": 1, "I": 1, "F": 1, "I;16": 1, "LA": 2, "RGB": 3, "YCbCr": 3,
               "CMYK": 4, "RGBA": 4, "RGBa": 4}


def read_image_header(image: Path) -> ImageHeader:
    """Dimensions and components WITHOUT decoding: `Image.open` is lazy."""
    try:
        with Image.open(image) as opened:
            width, height = opened.size
            if opened.mode == "P":
                components = 4 if "transparency" in opened.info else 3
            else:
                components = _COMPONENTS.get(opened.mode, len(opened.getbands()))
            return ImageHeader(width, height, components)
    except (OSError, Image.DecompressionBombError) as exc:
        raise UploadRejected("kmz.image-undecodable") from exc


@dataclass(frozen=True)
class Mosaic:
    image: Path
    box: GeographicBox
    width_px: int
    height_px: int
    used_tiles: int
    discarded_tiles: int


class MosaicComposer:
    """Joins the tiles of the finest level of detail into an RGBA canvas.

    A super-overlay also brings lower resolution previews for Google Earth;
    mixing them in would blur the mosaic, so they are discarded.
    """

    def __init__(self, max_megapixels: int) -> None:
        self.max_megapixels = max_megapixels

    def compose(self, overlays: list[Overlay], directory: Path) -> Mosaic:
        maximum = self.max_megapixels * 1_000_000
        tiles = []
        for o in overlays:
            header = read_image_header(o.image)
            if header.width <= 0 or header.height <= 0:
                raise UploadRejected("kmz.tile-invalid-dimensions")
            if header.pixels > maximum:
                raise UploadRejected("kmz.tile-too-large", megapixels=header.pixels // 1_000_000,
                                     maximum=self.max_megapixels)
            tiles.append((o, o.box.width_degrees / header.width,
                          o.box.height_degrees / header.height))

        res_x = min(t[1] for t in tiles)
        res_y = min(t[2] for t in tiles)
        level = [t for t in tiles
                 if t[1] <= res_x * _LEVEL_TOLERANCE and t[2] <= res_y * _LEVEL_TOLERANCE]
        west = min(t[0].box.west for t in level)
        east = max(t[0].box.east for t in level)
        south = min(t[0].box.south for t in level)
        north = max(t[0].box.north for t in level)
        width = max(1, round((east - west) / res_x))
        height = max(1, round((north - south) / res_y))
        if width * height > maximum:
            raise UploadRejected("kmz.mosaic-too-large", tiles=len(level),
                                 megapixels=width * height // 1_000_000, maximum=self.max_megapixels)

        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        try:
            for overlay, _, _ in level:
                b = overlay.box
                x0 = round((b.west - west) / res_x)
                x1 = round((b.east - west) / res_x)
                y0 = round((north - b.north) / res_y)
                y1 = round((north - b.south) / res_y)
                try:
                    with Image.open(overlay.image) as tile:
                        layer = tile.convert("RGBA").resize(
                            (max(1, x1 - x0), max(1, y1 - y0)), Image.Resampling.BILINEAR)
                except (OSError, Image.DecompressionBombError) as exc:
                    raise UploadRejected("kmz.tile-undecodable") from exc
                # Crop to the canvas edges: rounding can overflow by one pixel.
                layer = layer.crop((0, 0, min(layer.width, width - x0), min(layer.height, height - y0)))
                canvas.alpha_composite(layer, dest=(max(0, x0), max(0, y0)))
            directory.mkdir(parents=True, exist_ok=True)
            output = directory / "mosaic.tif"
            canvas.save(output, format="TIFF", compression="tiff_deflate")
        finally:
            canvas.close()
        return Mosaic(output, GeographicBox(north, south, east, west), width, height,
                      len(level), len(tiles) - len(level))


@dataclass(frozen=True)
class WorldImagePackage:
    zip: Path
    width_px: int
    height_px: int
    bands: int


def package_world_image(image: Path, box: GeographicBox, base_name: str,
                        directory: Path) -> WorldImagePackage:
    """Image + world file + .prj in a ZIP: the GeoServer WorldImage format."""
    extension = _extension(image.name)
    world_file_extension = _WORLD_FILE_EXTENSION.get(extension)
    if world_file_extension is None:
        raise UploadRejected("kmz.cannot-georeference", extension=extension,
                             formats=", ".join(_WORLD_FILE_EXTENSION))
    header = read_image_header(image)
    world_file = WorldFile.for_overlay(box, header.width, header.height)
    target = directory / f"{base_name}-worldimage.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(image, f"{base_name}.{extension}")
        archive.writestr(f"{base_name}.{world_file_extension}", world_file.content())
        archive.writestr(f"{base_name}.prj", _WGS84_PRJ)
    return WorldImagePackage(target, header.width, header.height, header.components)


def _resolution_cm(box: GeographicBox, width_px: int) -> Decimal | None:
    if width_px <= 0:
        return None
    metres = box.width_degrees * _METRES_PER_DEGREE / width_px
    if not metres > 0:
        return None
    return Decimal(repr(metres * 100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class KmzToWorldImageConverter:
    """Implements `KmzConverter`."""

    def __init__(self, reader: KmzReader, composer: MosaicComposer) -> None:
        self._reader = reader
        self._composer = composer

    def convert(self, kmz: Path, slug: LayerSlug) -> ConvertedRaster:
        # Temporary system folder: the conversion leaves nothing in the backend.
        temporary = Path(tempfile.mkdtemp(prefix=f"geoportal-kmz-{slug.value}-"))
        completed = False
        try:
            overlays = self._reader.read(kmz, temporary)
            image, box = overlays[0].image, overlays[0].box
            warnings: list[Message] = []
            if len(overlays) > 1:
                mosaic = self._composer.compose(overlays, temporary / "mosaic")
                image, box = mosaic.image, mosaic.box
                warnings.extend(_mosaic_warnings(mosaic))
            package = package_world_image(image, box, slug.value, temporary)
            metadata = GeoTiffMetadata(
                CrsStatus.DECLARED, 4326,
                Extent.in_wgs84(box.west, box.south, box.east, box.north),
                package.width_px, package.height_px, rgba_band_names(package.bands),
                _resolution_cm(box, package.width_px))
            completed = True
            return ConvertedRaster(package.zip, metadata, warnings, temporary, delete_recursively)
        finally:
            if not completed:
                delete_recursively(temporary)


def _mosaic_warnings(m: Mosaic) -> list[Message]:
    warnings = [Message.of("kmz.warning.mosaic", tiles=m.used_tiles, width=m.width_px,
                           height=m.height_px)]
    if m.discarded_tiles == 1:
        warnings.append(Message.of("kmz.warning.mosaic-discarded-one"))
    elif m.discarded_tiles > 1:
        warnings.append(Message.of("kmz.warning.mosaic-discarded-other", count=m.discarded_tiles))
    return warnings
