"""GetFeatureInfo against GeoServer."""

from __future__ import annotations

import json
import logging
import math

import httpx

from geoportal.analysis.domain.model.value_objects import BandValue
from geoportal.catalog.domain.model.aggregates import RasterLayer
from geoportal.shared.application.exceptions import MapServerUnavailable
from geoportal.shared.domain.exceptions import InvalidDomainValue
from geoportal.shared.domain.value_objects import Coordinate, Extent

log = logging.getLogger(__name__)

_METRES_PER_DEGREE = 111_320.0


def extract_bands(body: str | None) -> list[BandValue]:
    """First feature of the JSON response; only finite numeric properties."""
    if not body or not body.strip():
        return []
    try:
        root = json.loads(body)
    except json.JSONDecodeError as exc:
        raise MapServerUnavailable("The map server returned a response that is not valid JSON"
                                   ) from exc
    features = root.get("features") if isinstance(root, dict) else None
    if not isinstance(features, list) or not features:
        return []
    properties = features[0].get("properties") if isinstance(features[0], dict) else None
    if not isinstance(properties, dict):
        return []
    bands: list[BandValue] = []
    for name, value in properties.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if not math.isfinite(value):
            continue
        try:
            bands.append(BandValue(name, float(value)))
        except InvalidDomainValue as exc:
            raise MapServerUnavailable(f"Band '{name}' returned a value that cannot be read"
                                       ) from exc
    return bands


class GeoServerFeatureInfo:
    """Implements `PixelValues` with a GetFeatureInfo over a small window.

    The window is sized with the layer resolution so the central pixel of the
    map falls on the raster pixel the user clicked.
    """

    def __init__(self, client: httpx.Client, window_pixels: int, default_gsd_cm: float) -> None:
        self._client = client
        self._window = window_pixels
        self._default_gsd = default_gsd_cm

    def query(self, layer: RasterLayer, point: Coordinate) -> list[BandValue]:
        center = self._window // 2
        gsd = float(layer.gsd_cm) if layer.gsd_cm is not None else self._default_gsd
        half_side = (gsd / 100.0) * center / _METRES_PER_DEGREE
        bbox = Extent.window_centered_on(point, half_side)
        params = {
            "SERVICE": "WMS", "VERSION": "1.1.1", "REQUEST": "GetFeatureInfo",
            "LAYERS": layer.layer_name.qualified, "QUERY_LAYERS": layer.layer_name.qualified,
            "SRS": bbox.crs.code, "BBOX": bbox.as_ogc_bbox(),
            "WIDTH": self._window, "HEIGHT": self._window, "X": center, "Y": center,
            "INFO_FORMAT": "application/json", "FEATURE_COUNT": 1,
        }
        try:
            response = self._client.get("/wms", params=params, headers={"Accept": "application/json"})
            response.raise_for_status()
        except httpx.HTTPError as exc:
            log.error("GetFeatureInfo failed for layer %s: %s", layer.slug.value, exc)
            raise MapServerUnavailable("The map server did not answer the pixel query") from exc
        return extract_bands(response.text)
