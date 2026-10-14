"""GeoTIFF inspector: it reads the HEADER (IFD and GeoKeys), never the pixels.

It replaces GeoTools/GDAL without native dependencies of its own: only pyproj to
resolve the EPSG code and reproject the envelope. Reading only the header is not
a limitation but a defense: an 80 KB file can DECLARE 40,000 compressed
megapixels; here the declaration is read and the policy rejects it before anyone
tries to decompress it. GeoServer is the one that draws the pixels.

It supports classic TIFF (42) and BigTIFF (43), in both byte orders, with
georeferencing through ModelTiepoint + ModelPixelScale or ModelTransformation.
"""

from __future__ import annotations

import logging
import struct
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from pyproj import CRS, Transformer
from pyproj.exceptions import CRSError

from geoportal.shared.domain.value_objects import Extent
from geoportal.uploads.domain.exceptions import UploadRejected
from geoportal.uploads.domain.model.value_objects import (
    CrsStatus,
    DataType,
    GeoTiffMetadata,
    band_names,
)

log = logging.getLogger(__name__)

# TIFF / GeoTIFF tags of interest.
_WIDTH, _HEIGHT, _BITS, _PHOTOMETRIC, _SAMPLES, _EXTRA, _SAMPLE_FORMAT = (
    256, 257, 258, 262, 277, 338, 339)
_SCALE, _TIEPOINT, _TRANSFORMATION = 33550, 33922, 34264
_GEOKEYS, _GEO_DOUBLES, _GEO_ASCII = 34735, 34736, 34737

# GeoKey keys.
_MODEL, _RASTER_TYPE, _GEOGRAPHIC, _DATUM = 1024, 1025, 2048, 2050
_PROJECTED, _PROJECTION_TRANSFORM = 3072, 3075
_ORIGIN_LONGITUDE, _FALSE_EASTING, _FALSE_NORTHING, _ORIGIN_SCALE = 3080, 3082, 3083, 3092
_USER_DEFINED = 32767

# TIFF type -> (struct format, size).
_TYPES = {1: ("B", 1), 2: ("s", 1), 3: ("H", 2), 4: ("I", 4), 5: ("II", 8), 6: ("b", 1),
          7: ("B", 1), 8: ("h", 2), 9: ("i", 4), 10: ("ii", 8), 11: ("f", 4), 12: ("d", 8),
          16: ("Q", 8), 17: ("q", 8), 18: ("Q", 8)}

#: Cap of values read per tag. A hostile file can declare a count of billions;
#: no memory is reserved for that here.
_MAX_VALUES = 200_000
_METRES_PER_DEGREE = 111_320.0


class _UnreadableTiff(Exception):
    pass


@dataclass
class _Ifd:
    tags: dict[int, tuple]


def _read_ifd(f, order: str, bigtiff: bool) -> _Ifd:
    f.seek(0)
    header = f.read(16)
    if bigtiff:
        offset = struct.unpack(order + "Q", header[8:16])[0]
        count_format, count_size, entry_size, value_size = "Q", 8, 20, 8
    else:
        offset = struct.unpack(order + "I", header[4:8])[0]
        count_format, count_size, entry_size, value_size = "H", 2, 12, 4

    f.seek(offset)
    raw = f.read(count_size)
    if len(raw) != count_size:
        raise _UnreadableTiff("truncated IFD")
    entries = struct.unpack(order + count_format, raw)[0]
    if entries > 4096:
        raise _UnreadableTiff("IFD with too many entries")

    tags: dict[int, tuple] = {}
    for _ in range(entries):
        entry = f.read(entry_size)
        if len(entry) != entry_size:
            raise _UnreadableTiff("truncated IFD entry")
        if bigtiff:
            tag, kind, count = struct.unpack(order + "HHQ", entry[:12])
            field = entry[12:20]
        else:
            tag, kind, count = struct.unpack(order + "HHI", entry[:8])
            field = entry[8:12]
        if kind not in _TYPES or count == 0:
            continue
        fmt, size = _TYPES[kind]
        read_count = min(count, _MAX_VALUES)
        total_size = size * read_count
        position = f.tell()
        if size * count <= value_size:
            data = field[:total_size]
        else:
            f.seek(struct.unpack(order + ("Q" if bigtiff else "I"), field)[0])
            data = f.read(total_size)
            f.seek(position)
        if len(data) < total_size:
            continue
        if kind == 2:
            tags[tag] = (data.split(b"\x00", 1)[0].decode("latin-1"),)
        elif kind in (5, 10):
            pairs = struct.unpack(order + fmt * read_count, data)
            tags[tag] = tuple(pairs[i] / pairs[i + 1] if pairs[i + 1] else 0.0
                              for i in range(0, len(pairs), 2))
        else:
            tags[tag] = struct.unpack(order + fmt[0] * read_count, data)
    return _Ifd(tags)


def _geokeys(ifd: _Ifd) -> dict[int, object]:
    directory = ifd.tags.get(_GEOKEYS)
    if not directory or len(directory) < 4:
        return {}
    doubles = ifd.tags.get(_GEO_DOUBLES, ())
    text = (ifd.tags.get(_GEO_ASCII) or ("",))[0]
    keys: dict[int, object] = {}
    for i in range(directory[3]):
        base = 4 + i * 4
        if base + 3 >= len(directory):
            break
        key, location, count, value = directory[base:base + 4]
        if location == 0:
            keys[key] = value
        elif location == _GEO_DOUBLES:
            keys[key] = doubles[value] if value < len(doubles) else None
        elif location == _GEO_ASCII:
            keys[key] = text[value:value + count].rstrip("|")
    return keys


def _data_type(bits: int, sample_format: int) -> DataType:
    if sample_format == 3:
        return {32: DataType.FLOAT32, 64: DataType.FLOAT64}.get(bits, DataType.UNKNOWN)
    if sample_format == 2:
        return {16: DataType.INT16, 32: DataType.INT32}.get(bits, DataType.UNKNOWN)
    return {8: DataType.BYTE, 16: DataType.UINT16, 32: DataType.UINT32}.get(bits, DataType.UNKNOWN)


def _user_defined_utm_epsg(keys: dict[int, object]) -> int | None:
    """A «user defined» CRS that is really UTM over WGS84.

    Some photogrammetry programs write the loose parameters instead of the code.
    GeoTools identified them with an exhaustive search; here the case that
    matters in Peru (UTM WGS84) is recognized and the rest is declared not
    resolvable.
    """
    if keys.get(_PROJECTION_TRANSFORM) != 1:  # Transverse Mercator
        return None
    if keys.get(_GEOGRAPHIC) not in (4326, None) and keys.get(_DATUM) not in (6326, None):
        return None
    lon0, k0 = keys.get(_ORIGIN_LONGITUDE), keys.get(_ORIGIN_SCALE)
    fe, fn = keys.get(_FALSE_EASTING), keys.get(_FALSE_NORTHING)
    if not all(isinstance(v, (int, float)) for v in (lon0, k0, fe, fn)):
        return None
    zone = round((lon0 + 183) / 6)
    if not (1 <= zone <= 60 and abs(lon0 - (zone * 6 - 183)) < 1e-6
            and abs(k0 - 0.9996) < 1e-9 and abs(fe - 500_000) < 1e-3):
        return None
    if abs(fn) < 1e-3:
        return 32600 + zone
    if abs(fn - 10_000_000) < 1e-3:
        return 32700 + zone
    return None


def _resolve_epsg(keys: dict[int, object]) -> int | None:
    model = keys.get(_MODEL)
    code = keys.get(_PROJECTED) if model != 2 else None
    if not code or code == _USER_DEFINED:
        code = keys.get(_GEOGRAPHIC) if model == 2 or not code else code
    if isinstance(code, int) and code not in (0, _USER_DEFINED):
        try:
            CRS.from_epsg(code)
            return code
        except CRSError:
            return None
    return _user_defined_utm_epsg(keys)


def _native_corners(ifd: _Ifd, width: int, height: int, pixel_is_point: bool):
    shift = -0.5 if pixel_is_point else 0.0
    transformation = ifd.tags.get(_TRANSFORMATION)
    if transformation and len(transformation) >= 8:
        a, b, _, d, e, f_, _, h = transformation[:8]

        def to_model(i: float, j: float) -> tuple[float, float]:
            i, j = i + shift, j + shift
            return a * i + b * j + d, e * i + f_ * j + h
    else:
        scale = ifd.tags.get(_SCALE)
        tiepoint = ifd.tags.get(_TIEPOINT)
        if not scale or not tiepoint or len(tiepoint) < 6 or len(scale) < 2:
            return None
        sx, sy = scale[0], scale[1]
        i0, j0, x0, y0 = tiepoint[0], tiepoint[1], tiepoint[3], tiepoint[4]

        def to_model(i: float, j: float) -> tuple[float, float]:
            return x0 + (i + shift - i0) * sx, y0 - (j + shift - j0) * sy

    # Densified edges: a reprojected UTM envelope is not a rectangle in degrees,
    # and with only four corners it would fall short on the sides.
    steps = 20
    points = []
    for k in range(steps + 1):
        t = k / steps
        points += [to_model(t * width, 0), to_model(t * width, height),
                   to_model(0, t * height), to_model(width, t * height)]
    return points


def _wgs84_envelope(points, epsg: int) -> Extent | None:
    try:
        if epsg == 4326:
            xs, ys = [p[0] for p in points], [p[1] for p in points]
        else:
            transformer = Transformer.from_crs(epsg, 4326, always_xy=True)
            xs, ys = transformer.transform([p[0] for p in points], [p[1] for p in points])
        xs = [x for x in xs if x == x and abs(x) != float("inf")]
        ys = [y for y in ys if y == y and abs(y) != float("inf")]
        if not xs or not ys:
            return None
        return Extent.in_wgs84(min(xs), min(ys), max(xs), max(ys))
    except Exception as exc:  # noqa: BLE001 — any projection failure = not coherent
        log.warning("The GeoTIFF envelope could not be reprojected to WGS84: %s", exc)
        return None


def _resolution_cm(extent: Extent | None, width_px: int) -> Decimal | None:
    if extent is None or width_px <= 0:
        return None
    metres_per_pixel = extent.width * _METRES_PER_DEGREE / width_px
    if not metres_per_pixel > 0:
        return None
    return Decimal(repr(metres_per_pixel * 100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class GeoTiffHeaderInspector:
    """Implements `GeoTiffInspector`."""

    def inspect(self, file: Path) -> GeoTiffMetadata:
        try:
            with file.open("rb") as f:
                header = f.read(4)
                if header[:2] == b"II":
                    order = "<"
                elif header[:2] == b"MM":
                    order = ">"
                else:
                    raise _UnreadableTiff("no byte order mark")
                magic = struct.unpack(order + "H", header[2:4])[0]
                if magic not in (42, 43):
                    raise _UnreadableTiff("unknown magic number")
                ifd = _read_ifd(f, order, magic == 43)
        except (_UnreadableTiff, struct.error, OSError) as exc:
            log.warning("File %s could not be read as TIFF: %s", file.name, exc)
            raise UploadRejected("geotiff.unreadable") from exc

        t = ifd.tags
        width = int((t.get(_WIDTH) or (0,))[0])
        height = int((t.get(_HEIGHT) or (0,))[0])
        samples = int((t.get(_SAMPLES) or (1,))[0])
        bits = int((t.get(_BITS) or (1,))[0])
        sample_format = int((t.get(_SAMPLE_FORMAT) or (1,))[0])
        palette = (t.get(_PHOTOMETRIC) or (None,))[0] == 3
        if palette:
            # An image with a palette is RENDERED in colour: GeoServer exposes its
            # indexes as a single band, and that is how the policy treats it.
            samples = 1
        names = band_names(samples, palette)
        data_type = _data_type(bits, sample_format)

        keys = _geokeys(ifd)
        georeferenced = bool(keys) or _SCALE in t or _TRANSFORMATION in t
        if not georeferenced or not keys:
            return GeoTiffMetadata(CrsStatus.MISSING, None, None, width, height, names, None,
                                   data_type, palette)

        epsg = _resolve_epsg(keys)
        if epsg is None:
            return GeoTiffMetadata(CrsStatus.NOT_RESOLVABLE, None, None, width, height, names,
                                   None, data_type, palette)

        corners = _native_corners(ifd, width, height, keys.get(_RASTER_TYPE) == 2)
        extent = _wgs84_envelope(corners, epsg) if corners else None
        return GeoTiffMetadata(CrsStatus.DECLARED, epsg, extent, width, height, names,
                               _resolution_cm(extent, width), data_type, palette)
