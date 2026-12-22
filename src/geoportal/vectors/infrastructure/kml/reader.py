"""Safe reading of a vector KML: points, lines and polygons → GeoJSON."""

from __future__ import annotations

import io
import math
import re
from collections import Counter
from collections.abc import Iterator
from html.parser import HTMLParser
from typing import Any
from xml.etree.ElementTree import Element

import shapely
from defusedxml import ElementTree as SafeXml
from defusedxml.common import DefusedXmlException
from shapely.errors import GEOSException
from shapely.geometry import mapping, shape
from shapely.geometry.base import BaseGeometry

from geoportal.vectors.domain.exceptions import VectorRejected
from geoportal.vectors.domain.model.value_objects import (
    Bounds,
    GeometryFamily,
    VectorContent,
    VectorFeature,
    VectorLimits,
)

# Elements below a placemark.
MAX_ELEMENTS_PER_PLACEMARK = 50_000
MAX_NAME_LENGTH = 255
MAX_DESCRIPTION_LENGTH = 4000
MAX_ATTRIBUTE_NAME_LENGTH = 64
MAX_ATTRIBUTE_VALUE_LENGTH = 1000

_GEOMETRIES = {"Point", "LineString", "LinearRing", "Polygon", "MultiGeometry", "Track",
               "MultiTrack", "Model"}
_OVERLAYS = {"GroundOverlay", "ScreenOverlay", "PhotoOverlay"}
_TOKEN = re.compile(r"\S+")
_COMMA = re.compile(r"\s*,\s*")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_SPACES = re.compile(r"[ \t\r\f\v]+")


def _local(tag: Any) -> str:
    """Name without namespace: {http://www.opengis.net/kml/2.2}Point → Point."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(element: Element, name: str) -> Iterator[Element]:
    return (child for child in element if _local(child.tag) == name)


def _child(element: Element, name: str) -> Element | None:
    return next(_children(element, name), None)


class _TextExtractor(HTMLParser):
    """The text of an HTML fragment."""

    _BLOCKS = {"br", "p", "div", "li", "tr", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5",
               "h6", "hr"}
    _SKIPPED = {"script", "style"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self._SKIPPED:
            self._skipping += 1
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs) -> None:
        if tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIPPED:
            self._skipping = max(0, self._skipping - 1)
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def plain_text(value: str | None, limit: int) -> str | None:
    """Readable text, without HTML, without control characters and capped."""
    if value is None:
        return None
    text = value
    if "<" in text or "&" in text:
        extractor = _TextExtractor()
        extractor.feed(text)
        extractor.close()
        text = "".join(extractor.parts)
    text = _CONTROL.sub("", text)
    lines = (_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    text = "\n".join(line for line in lines if line)
    if len(text) > limit:
        text = text[:limit - 1].rstrip() + "…"
    return text or None


def _clean(value: str | None, limit: int) -> str:
    return _CONTROL.sub("", value or "").strip()[:limit]


def _families(geometry: BaseGeometry) -> frozenset[GeometryFamily]:
    kind = geometry.geom_type
    if kind in ("Point", "MultiPoint"):
        return frozenset({GeometryFamily.POINT})
    if kind in ("LineString", "MultiLineString", "LinearRing"):
        return frozenset({GeometryFamily.LINE})
    if kind in ("Polygon", "MultiPolygon"):
        return frozenset({GeometryFamily.POLYGON})
    found: set[GeometryFamily] = set()
    for part in getattr(geometry, "geoms", ()):
        found |= _families(part)
    return frozenset(found)


def _combine(parts: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    kinds = {p["type"] for p in parts}
    if kinds == {"Point"}:
        return {"type": "MultiPoint", "coordinates": [p["coordinates"] for p in parts]}
    if kinds == {"LineString"}:
        return {"type": "MultiLineString", "coordinates": [p["coordinates"] for p in parts]}
    if kinds == {"Polygon"}:
        return {"type": "MultiPolygon", "coordinates": [p["coordinates"] for p in parts]}
    return {"type": "GeometryCollection", "geometries": parts}


class _Reading:
    """State of the reading of ONE file."""

    def __init__(self, limits: VectorLimits) -> None:
        self.limits = limits
        self.stack: list[Element] = []
        self.placemark_level: int | None = None
        self.placemark_elements = 0
        self.features: list[VectorFeature] = []
        self.bounds: Bounds | None = None
        self.vertices = 0
        self.ignored: Counter[str] = Counter()
        self.repaired = 0
        self.closed_rings = 0
        self.truncated_attributes = 0

    # --- stream ----------------------------------------------------------------
    def start(self, element: Element) -> None:
        if not self.stack and _local(element.tag) != "kml":
            raise VectorRejected("kml.not-kml")
        self.stack.append(element)
        if len(self.stack) > self.limits.max_depth:
            raise VectorRejected("kml.too-deep", maximum=self.limits.max_depth)
        if self.placemark_level is not None:
            self.placemark_elements += 1
            if self.placemark_elements > MAX_ELEMENTS_PER_PLACEMARK:
                raise VectorRejected("kml.placemark-too-complex",
                                     maximum=MAX_ELEMENTS_PER_PLACEMARK)
        elif _local(element.tag) == "Placemark":
            self.placemark_level = len(self.stack)
            self.placemark_elements = 0

    def end(self, element: Element) -> None:
        level = len(self.stack)
        if self.placemark_level is not None and level > self.placemark_level:
            # Inside a placemark: its subtree is read whole when it closes.
            self.stack.pop()
            return
        name = _local(element.tag)
        if level == self.placemark_level:
            self._placemark(element)
            self.placemark_level = None
        elif name in _OVERLAYS:
            self.ignored["Overlay"] += 1
        elif name == "NetworkLink":
            self.ignored["NetworkLink"] += 1
        self.stack.pop()
        # Already dealt with: it is released so the tree does not grow with the file.
        element.clear()
        if self.stack:
            parent = self.stack[-1]
            if len(parent) and parent[0] is element:
                del parent[0]
            elif element in list(parent):
                parent.remove(element)

    def result(self) -> VectorContent:
        return VectorContent(tuple(self.features), self.bounds, self.vertices,
                             dict(self.ignored), self.repaired, self.closed_rings,
                             self.truncated_attributes)

    # --- placemark --------------------------------------------------------------
    def _placemark(self, placemark: Element) -> None:
        geometry_element = next((c for c in placemark if _local(c.tag) in _GEOMETRIES), None)
        if geometry_element is None:
            self.ignored["Empty"] += 1
            return
        if _local(geometry_element.tag) == "Model":
            self.ignored["Model"] += 1
            return

        geometry = self._valid(_combine(self._parts(geometry_element)))
        if geometry is None:
            self.ignored["Empty"] += 1
            return
        if len(self.features) >= self.limits.max_features:
            raise VectorRejected("kml.too-many-features", maximum=self.limits.max_features)

        min_lon, min_lat, max_lon, max_lat = geometry.bounds
        bounds = Bounds(min_lon, min_lat, max_lon, max_lat)
        self.bounds = bounds if self.bounds is None else self.bounds.union(bounds)
        self.features.append(VectorFeature(
            geometry=mapping(geometry),
            families=_families(geometry),
            name=plain_text(self._text(placemark, "name"), MAX_NAME_LENGTH),
            description=plain_text(self._text(placemark, "description"), MAX_DESCRIPTION_LENGTH),
            attributes=self._attributes(placemark),
        ))

    @staticmethod
    def _text(element: Element, name: str) -> str | None:
        found = _child(element, name)
        return None if found is None else "".join(found.itertext())

    def _attributes(self, placemark: Element) -> dict[str, str]:
        extended = _child(placemark, "ExtendedData")
        if extended is None:
            return {}
        attributes: dict[str, str] = {}
        for item in extended.iter():
            kind = _local(item.tag)
            if kind == "Data":
                value = self._text(item, "value")
            elif kind == "SimpleData":
                value = item.text
            else:
                continue
            key = _clean(item.get("name"), MAX_ATTRIBUTE_NAME_LENGTH)
            if not key or key in attributes:
                continue
            if len(attributes) >= self.limits.max_attributes:
                self.truncated_attributes += 1
                break
            attributes[key] = _clean(value, MAX_ATTRIBUTE_VALUE_LENGTH)
        return attributes

    # --- geometry ---------------------------------------------------------------
    def _parts(self, element: Element) -> list[dict[str, Any]]:
        """Simple geometries (Point, LineString, Polygon) of an element."""
        kind = _local(element.tag)
        if kind == "Point":
            points = self._coordinates(element)
            return [{"type": "Point", "coordinates": points[0]}] if points else []
        if kind in ("LineString", "LinearRing"):
            points = self._coordinates(element)
            return [{"type": "LineString", "coordinates": points}] if len(set(points)) >= 2 else []
        if kind == "Polygon":
            outer = self._ring(_child(element, "outerBoundaryIs"))
            if outer is None:
                return []
            holes = [ring for boundary in _children(element, "innerBoundaryIs")
                     for ring in (self._ring(boundary, every=True) or [])]
            return [{"type": "Polygon", "coordinates": [outer, *holes]}]
        if kind == "MultiGeometry":
            parts: list[dict[str, Any]] = []
            for child in element:
                name = _local(child.tag)
                if name == "Model":
                    self.ignored["Model"] += 1
                elif name in _GEOMETRIES:
                    parts += self._parts(child)
            return parts
        if kind == "Track":
            points = self._track(element)
            if len(set(points)) >= 2:
                return [{"type": "LineString", "coordinates": points}]
            return [{"type": "Point", "coordinates": points[0]}] if points else []
        if kind == "MultiTrack":
            return [part for track in _children(element, "Track") for part in self._parts(track)]
        return []

    def _ring(self, boundary: Element | None, every: bool = False):
        """The LinearRing of a boundary, closed."""
        if boundary is None:
            return None
        rings = []
        for ring in _children(boundary, "LinearRing"):
            points = self._coordinates(ring)
            if len(points) >= 3 and points[0] != points[-1]:
                points.append(points[0])
                self.closed_rings += 1
            if len(set(points)) >= 3:
                rings.append(points)
            if not every:
                break
        if every:
            return rings
        return rings[0] if rings else None

    def _coordinates(self, element: Element) -> list[tuple[float, float]]:
        """`lon,lat[,alt] lon,lat[,alt] …`. The altitude is dropped."""
        node = _child(element, "coordinates")
        text = node.text if node is not None else None
        if not text:
            return []
        points = []
        for match in _TOKEN.finditer(_COMMA.sub(",", text.strip())):
            token = match.group()
            values = token.split(",")
            if len(values) < 2:
                raise VectorRejected("kml.coordinates-invalid", value=token[:40])
            points.append(self._vertex(values[0], values[1], token))
        return points

    def _track(self, track: Element) -> list[tuple[float, float]]:
        """`<gx:coord>lon lat alt</gx:coord>`: separated by spaces, not commas."""
        points = []
        for coord in _children(track, "coord"):
            values = (coord.text or "").split()
            if len(values) < 2:
                raise VectorRejected("kml.coordinates-invalid", value=(coord.text or "")[:40])
            points.append(self._vertex(values[0], values[1], coord.text or ""))
        return points

    def _vertex(self, lon_text: str, lat_text: str, original: str) -> tuple[float, float]:
        self.vertices += 1
        if self.vertices > self.limits.max_vertices:
            raise VectorRejected("kml.too-many-vertices", maximum=self.limits.max_vertices)
        try:
            lon, lat = float(lon_text), float(lat_text)
        except ValueError:
            raise VectorRejected("kml.coordinates-invalid", value=original[:40]) from None
        if not (math.isfinite(lon) and math.isfinite(lat)
                and -180 <= lon <= 180 and -90 <= lat <= 90):
            raise VectorRejected("kml.coordinates-out-of-range", value=original[:40])
        return lon, lat

    def _valid(self, geometry: dict[str, Any] | None) -> BaseGeometry | None:
        if geometry is None:
            return None
        try:
            built = shape(geometry)
            if built.is_empty:
                return None
            if not built.is_valid:
                built = shapely.make_valid(built)
                self.repaired += 1
        except (ValueError, TypeError, GEOSException):
            return None
        return None if built.is_empty else built


class SafeKmlReader:
    """Implements `KmlReader`."""

    def read(self, content: bytes, limits: VectorLimits) -> VectorContent:
        reading = _Reading(limits)
        try:
            for event, element in SafeXml.iterparse(io.BytesIO(content), events=("start", "end"),
                                                    forbid_dtd=True):
                if event == "start":
                    reading.start(element)
                else:
                    reading.end(element)
        except DefusedXmlException as exc:
            raise VectorRejected("kml.dtd-forbidden") from exc
        except SafeXml.ParseError as exc:
            raise VectorRejected("kml.invalid-xml") from exc
        return reading.result()
