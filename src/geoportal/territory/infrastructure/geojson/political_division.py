"""Political division of Peru from packaged GeoJSON (geoBoundaries).

Without going to the internet: the boundaries travel with the application. They
are loaded once, lazily, into an STRtree spatial index.
"""

from __future__ import annotations

import gzip
import json
import logging
import threading
import time
from pathlib import Path

from shapely import STRtree
from shapely.geometry import box, shape
from shapely.geometry.base import BaseGeometry

from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import Extent
from geoportal.territory.domain.model.value_objects import AdministrativeLocation

log = logging.getLogger(__name__)

_DATA = Path(__file__).parent / "data"
DEPARTMENTS = _DATA / "peru-departments.geojson.gz"
PROVINCES = _DATA / "peru-provinces.geojson.gz"
_MAX_PER_LEVEL = 3
_MIN_SIDE = 1e-5
_COMMON_NAMES = {"Municipalidad Metropolitana de Lima": "Lima", "El Callao": "Callao"}


class _Level:
    def __init__(self, names: list[str], geometries: list[BaseGeometry]) -> None:
        self.names = names
        self.geometries = geometries
        self.tree = STRtree(geometries)


class GeoJsonPoliticalDivision:
    """Implements `PoliticalDivision`."""

    def __init__(self) -> None:
        self._levels: tuple[_Level, _Level, set[str]] | None = None
        self._lock = threading.Lock()

    def _load(self) -> tuple[_Level, _Level, set[str]]:
        if self._levels is None:
            with self._lock:
                if self._levels is None:
                    start = time.monotonic()
                    names: set[str] = set()
                    departments = self._index(DEPARTMENTS, names)
                    provinces = self._index(PROVINCES, names)
                    self._levels = (departments, provinces, names)
                    log.info("Political division loaded: %d units in %d ms", len(names),
                             (time.monotonic() - start) * 1000)
        return self._levels

    @staticmethod
    def _index(path: Path, known: set[str]) -> _Level:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            data = json.load(f)
        names, geometries = [], []
        for feature in data.get("features", []):
            name = (feature.get("properties", {}).get("shapeName") or "").strip()
            name = _COMMON_NAMES.get(name, name)
            try:
                geometry = shape(feature.get("geometry"))
            except Exception:  # noqa: BLE001 — an unreadable unit does not bring down the rest
                continue
            if not name or geometry.is_empty:
                continue
            if not geometry.is_valid:
                geometry = geometry.buffer(0)
            names.append(name)
            geometries.append(geometry)
            known.add(name)
        return _Level(names, geometries)

    def locate(self, extent: Extent) -> AdministrativeLocation:
        departments, provinces, _ = self._load()
        area = _box(extent)
        return AdministrativeLocation(_covering(departments, area), _covering(provinces, area))

    def known_names(self) -> set[str]:
        return self._load()[2]

    def attribution(self) -> Message:
        return Message.of("territory.attribution")


def _box(e: Extent) -> BaseGeometry:
    min_x, max_x, min_y, max_y = e.min_x, e.max_x, e.min_y, e.max_y
    if max_x - min_x < _MIN_SIDE:
        c = (min_x + max_x) / 2
        min_x, max_x = c - _MIN_SIDE / 2, c + _MIN_SIDE / 2
    if max_y - min_y < _MIN_SIDE:
        c = (min_y + max_y) / 2
        min_y, max_y = c - _MIN_SIDE / 2, c + _MIN_SIDE / 2
    return box(min_x, min_y, max_x, max_y)


def _covering(level: _Level, area: BaseGeometry) -> list[str]:
    """The units that overlap the box, from largest to smallest overlap (at most 3)."""
    overlaps: dict[str, float] = {}
    for i in level.tree.query(area):
        geometry = level.geometries[i]
        try:
            if not geometry.intersects(area):
                continue
            size = geometry.intersection(area).area
        except Exception:  # noqa: BLE001 — troublesome geometry: its envelope is used
            size = geometry.envelope.intersection(area).area
        overlaps[level.names[i]] = overlaps.get(level.names[i], 0.0) + size
    ordered = sorted(overlaps.items(), key=lambda kv: (-kv[1], kv[0]))
    return [name for name, _ in ordered[:_MAX_PER_LEVEL]]
