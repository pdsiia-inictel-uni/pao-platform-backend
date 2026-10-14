"""Value Objects of the layer uploads."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum

from geoportal.shared.domain.exceptions import InvalidDomainValue
from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import Extent
from geoportal.uploads.domain.exceptions import UploadRejected


class DataType(Enum):
    # (bits, decimal, signed): the sign keeps INT16 and UINT16 apart, otherwise
    # the Enum would turn one into an alias of the other.
    BYTE = (8, False, False)
    UINT16 = (16, False, False)
    INT16 = (16, False, True)
    UINT32 = (32, False, False)
    INT32 = (32, False, True)
    FLOAT32 = (32, True, True)
    FLOAT64 = (64, True, True)
    UNKNOWN = (0, False, False)

    @property
    def bits(self) -> int:
        return self.value[0]

    @property
    def is_decimal(self) -> bool:
        return self.value[1]

    @property
    def description(self) -> Message:
        return Message.of(f"data-type.{self.name}")

    @property
    def exceeds_eight_bits(self) -> bool:
        return self.bits > 8

    @staticmethod
    def parse(value: str | None) -> DataType:
        if not value or not value.strip():
            return DataType.UNKNOWN
        try:
            return DataType[value.strip()]
        except KeyError:
            return DataType.UNKNOWN


class Representation(Enum):
    COLOR = "COLOR"
    INDEX_RAMP = "INDEX_RAMP"


class ProductType(Enum):
    """What the layer represents. The user declares it: it is not deduced from
    the file (an RGB GeoTIFF can be an orthomosaic or a satellite scene)."""

    ORTHOMOSAIC = "ORTHOMOSAIC"
    VEGETATION_INDEX = "VEGETATION_INDEX"
    HEATMAP = "HEATMAP"
    SATELLITE_IMAGE = "SATELLITE_IMAGE"

    @property
    def label(self) -> Message:
        return Message.of(f"product-type.{self.name}")

    def name_for(self, count: int) -> Message:
        return Message.of(f"product-type.{self.name}.{'one' if count == 1 else 'other'}")

    @staticmethod
    def parse(value: str | None) -> ProductType:
        if not value or not value.strip():
            return ProductType.ORTHOMOSAIC
        try:
            return ProductType[value.strip().upper()]
        except KeyError:
            raise UploadRejected("upload.unknown-product-type") from None

    def representation(self, bands: int, data_type: DataType | None) -> Representation:
        single_band = 1 <= bands <= 2
        if (self is ProductType.VEGETATION_INDEX and single_band
                and data_type is not None and data_type.is_decimal):
            return Representation.INDEX_RAMP
        return Representation.COLOR


class CrsStatus(Enum):
    DECLARED = "DECLARED"
    MISSING = "MISSING"
    NOT_RESOLVABLE = "NOT_RESOLVABLE"


_RGBA_NAMES = ("RED_BAND", "GREEN_BAND", "BLUE_BAND", "ALPHA_BAND")


def band_names(count: int, with_palette: bool) -> tuple[str, ...]:
    """The same names GeoServer exposes in GetFeatureInfo."""
    if count == 1:
        return ("PALETTE_INDEX" if with_palette else "GRAY_INDEX",)
    if count == 2:
        return ("GRAY_INDEX", "ALPHA_BAND")
    return rgba_band_names(count)


def rgba_band_names(count: int) -> tuple[str, ...]:
    return tuple(_RGBA_NAMES[i] if i < len(_RGBA_NAMES) else f"BAND_{i + 1}"
                 for i in range(max(0, count)))


@dataclass(frozen=True)
class GeoTiffMetadata:
    """What is read from the header BEFORE handing the file to GeoServer."""

    crs_status: CrsStatus
    epsg_code: int | None
    wgs84_extent: Extent | None
    width_px: int
    height_px: int
    band_names: tuple[str, ...] = field(default_factory=tuple)
    gsd_cm: Decimal | None = None
    data_type: DataType = DataType.UNKNOWN
    with_palette: bool = False

    @property
    def band_count(self) -> int:
        return len(self.band_names)

    @property
    def total_pixels(self) -> int:
        return self.width_px * self.height_px

    @property
    def has_alpha_channel(self) -> bool:
        return "ALPHA_BAND" in self.band_names

    @property
    def is_single_band(self) -> bool:
        n = self.band_count
        return n == 1 or (n == 2 and self.has_alpha_channel)


@dataclass(frozen=True)
class UploadLimits:
    max_size_bytes: int
    max_megapixels: int
    min_bands: int
    max_bands: int
    max_uploads_per_source: int

    def __post_init__(self) -> None:
        if self.max_size_bytes <= 0:
            raise InvalidDomainValue("upload-limits.size-not-positive")
        if self.max_megapixels <= 0:
            raise InvalidDomainValue("upload-limits.megapixels-not-positive")
        if self.min_bands < 1 or self.max_bands < self.min_bands:
            raise InvalidDomainValue("upload-limits.band-range", minimum=self.min_bands,
                                     maximum=self.max_bands)
        if self.max_uploads_per_source <= 0:
            raise InvalidDomainValue("upload-limits.per-source-not-positive")

    @property
    def max_pixels(self) -> int:
        return self.max_megapixels * 1_000_000

    @property
    def max_size_mb(self) -> int:
        return self.max_size_bytes // (1024 * 1024)


class UploadFormat(Enum):
    GEOTIFF = ".tif"
    KMZ = ".kmz"

    @property
    def file_extension(self) -> str:
        return self.value


HEADER_BYTES = 4


def is_tiff(header: bytes) -> bool:
    if len(header) < HEADER_BYTES:
        return False
    if header[:2] == b"II":
        magic = header[2] | (header[3] << 8)
    elif header[:2] == b"MM":
        magic = (header[2] << 8) | header[3]
    else:
        return False
    return magic in (42, 43)  # classic TIFF and BigTIFF


def is_zip(header: bytes) -> bool:
    return len(header) >= HEADER_BYTES and header[:4] == b"PK\x03\x04"


def recognize_format(header: bytes) -> UploadFormat:
    """By the SIGNATURE of the first bytes, never by the name."""
    if is_tiff(header):
        return UploadFormat.GEOTIFF
    if is_zip(header):
        return UploadFormat.KMZ
    raise UploadRejected("upload.unknown-format")


@dataclass(frozen=True)
class GeographicBox:
    """The validated `<LatLonBox>` of a KMZ."""

    north: float
    south: float
    east: float
    west: float

    def __post_init__(self) -> None:
        for value, bound in ((self.north, "north"), (self.south, "south"),
                             (self.east, "east"), (self.west, "west")):
            if not math.isfinite(value):
                raise UploadRejected("kmz.bound-not-finite", bound=bound)
        if self.north > 90 or self.south < -90:
            raise UploadRejected("kmz.latitudes-out-of-range", north=self.north, south=self.south)
        if self.east > 180 or self.west < -180:
            raise UploadRejected("kmz.longitudes-out-of-range", east=self.east, west=self.west)
        if self.north <= self.south:
            raise UploadRejected("kmz.north-not-greater", north=self.north, south=self.south)
        if self.east <= self.west:
            raise UploadRejected("kmz.east-not-greater", east=self.east, west=self.west)

    @property
    def width_degrees(self) -> float:
        return self.east - self.west

    @property
    def height_degrees(self) -> float:
        return self.north - self.south


def _plain_number(value: float) -> str:
    return format(Decimal(repr(value)), "f")


@dataclass(frozen=True)
class WorldFile:
    """World file of an unrotated overlay: the origin is the CENTRE of the upper
    left pixel, not its corner."""

    pixel_size_x: float
    row_rotation: float
    column_rotation: float
    pixel_size_y: float
    origin_x: float
    origin_y: float

    @staticmethod
    def for_overlay(box: GeographicBox, width_px: int, height_px: int) -> WorldFile:
        if width_px <= 0 or height_px <= 0:
            raise UploadRejected("kmz.image-invalid-dimensions", width=width_px, height=height_px)
        tx = box.width_degrees / width_px
        ty = -box.height_degrees / height_px
        return WorldFile(tx, 0.0, 0.0, ty, box.west + tx / 2, box.north + ty / 2)

    def content(self) -> str:
        values = (self.pixel_size_x, self.row_rotation, self.column_rotation,
                  self.pixel_size_y, self.origin_x, self.origin_y)
        return "".join(_plain_number(v) + "\n" for v in values)


_DEFAULT_TITLE = "Uploaded orthophoto"


def title_from_filename(original_name: str | None) -> str:
    """Sanitized PRESENTATION text. Never used to build a path."""
    if not original_name or not original_name.strip():
        return _DEFAULT_TITLE
    base = re.split(r"[\\/]", original_name)[-1]
    if base.startswith("."):
        return _DEFAULT_TITLE
    dot = base.rfind(".")
    if dot > 0:
        base = base[:dot]
    clean = "".join(c if (unicodedata.category(c)[0] in "LN" or c in " ._-") else " " for c in base)
    clean = re.sub(r"\s+", " ", clean).strip()
    clean = re.sub(r"^[._\-\s]+", "", clean)
    clean = re.sub(r"[._\-\s]+$", "", clean)
    if len(clean) > 120:
        clean = clean[:120].strip()
    return clean or _DEFAULT_TITLE
