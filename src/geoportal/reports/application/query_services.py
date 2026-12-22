
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.reports.application.outbound_services import (
    ProjectFlights,
    ProjectLayer,
    ProjectRasters,
    ReportExtractor,
)
from geoportal.reports.domain.exceptions import ChatUnavailable, FlightNotFound
from geoportal.reports.domain.model.value_objects import FlightReference
from geoportal.reports.domain.services import chat_unavailable_reason, compare_with_layers
from geoportal.shared.application.i18n import Translator
from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import Extent
from geoportal.territory.domain.model.value_objects import AdministrativeLocation
from geoportal.territory.domain.repositories import PoliticalDivision
from geoportal.uploads.domain.model.value_objects import DataType, ProductType
from geoportal.vectors.application.query_services import VectorLayerQueryService

log = logging.getLogger(__name__)


def facts_with_labels(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Adds the translatable label of each fact (its key is `key` or `factKey`)."""
    return [{**f, "label": Message.of(f"fact.{f.get('key') or f.get('factKey')}")} for f in facts]


def warnings_as_messages(warnings: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    result = []
    for w in warnings or []:
        message = w.get("message")
        if isinstance(message, dict) and "code" in message:
            message = Message.from_dict(message)
        result.append({"code": w.get("code"), "message": message, "detail": w.get("detail") or {}})
    return result


class FlightContext:
    """Checks in the database that the flight belongs to the project."""

    def __init__(self, projects: ProjectQueryService, flights: ProjectFlights) -> None:
        self._projects = projects
        self._flights = flights

    def require(self, project_id: int, flight_id: int) -> FlightReference:
        self._projects.require(project_id)
        flight = self._flights.by_id(project_id, flight_id)
        if flight is None:
            raise FlightNotFound("flight.not-found", flight_id=flight_id, project_id=project_id)
        return flight


class FlightQueryService:
    def __init__(self, projects: ProjectQueryService, context: FlightContext,
                 extractor: ReportExtractor, rasters: ProjectRasters) -> None:
        self._projects = projects
        self._context = context
        self._extractor = extractor
        self._rasters = rasters

    def flights(self, project_id: int) -> list[dict[str, Any]]:
        self._projects.require(project_id)
        return self._extractor.flights(project_id)

    def status(self, project_id: int, flight_id: int) -> dict[str, Any]:
        flight = self._context.require(project_id, flight_id)
        row = self._extractor.status(flight.id)
        base = {"flightId": flight.id, "flightCode": flight.code}
        if row is None:
            # A flight without a report is a legitimate state («no report»), not an error.
            return {**base, "status": None, "indexStatus": None, "chatAvailable": False,
                    "chatReason": chat_unavailable_reason(None, None)}
        reason = chat_unavailable_reason(row.get("status"), row.get("indexStatus"))
        return {**base, **row, "warnings": warnings_as_messages(row.get("warnings")),
                "chatAvailable": reason is None, "chatReason": reason}

    def geojson(self, project_id: int, flight_id: int) -> dict[str, Any]:
        flight = self._context.require(project_id, flight_id)
        return self._extractor.geojson(flight.id)

    def validation(self, project_id: int, flight_id: int) -> dict[str, Any]:
        flight = self._context.require(project_id, flight_id)
        published = self._rasters.rasters_of(flight.id)
        declared: dict[str, str] = {}
        box = None
        if self._extractor.facts(flight.id):
            declared = self._extractor.assets(flight.id)
            b = self._extractor.bounding_box(flight.id)
            if b:
                box = Extent.in_wgs84(b["minLon"], b["minLat"], b["maxLon"], b["maxLat"])
        findings = compare_with_layers(declared, published, box)
        return {"flightId": flight.id, "flightCode": flight.code, "declared": declared,
                "published": [{"slug": p.slug, "title": p.title} for p in published],
                "findings": [{"code": f.code, "severity": f.severity.value, "message": f.message}
                             for f in findings]}

    def link_layer(self, project_id: int, flight_id: int, slug: str) -> None:
        flight = self._context.require(project_id, flight_id)
        if not self._rasters.link(slug, flight.id, project_id):
            raise FlightNotFound("layer.not-in-project")
        log.info("Layer %s linked to flight %s", slug, flight.id)

    def require_chat_available(self, project_id: int, flight_id: int) -> dict[str, Any]:
        status = self.status(project_id, flight_id)
        if not status["chatAvailable"]:
            reason: Message = status["chatReason"]
            raise ChatUnavailable(reason.code, **reason.params)
        return status

    def layers(self, project_id: int) -> list[dict[str, Any]]:
        self._projects.require(project_id)
        result = []
        for layer in self._rasters.layers_of_project(project_id):
            product = ProductType.parse(layer.product_type)
            data_type = DataType.parse(layer.data_type)
            result.append({
                "slug": layer.slug, "title": layer.title, "wmsLayer": layer.wms_layer,
                "nativeSrid": layer.native_srid,
                "extent": {"minLon": layer.min_lon, "minLat": layer.min_lat,
                           "maxLon": layer.max_lon, "maxLat": layer.max_lat},
                "gsdCm": layer.gsd_cm, "capturedOn": layer.captured_on,
                "flightId": layer.flight_id, "flightCode": layer.flight_code,
                "productType": product.name, "productLabel": product.label,
                "representation": product.representation(layer.bands, data_type).value,
                "bands": layer.bands, "dataType": data_type.name,
            })
        return result


_MIN_SIDE = 1e-5
_KML = "KML"


@dataclass(frozen=True)
class _Area:
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
    center_lon: float
    center_lat: float
    origin: str

    def as_extent(self) -> Extent:
        mx = max(self.max_lon - self.min_lon, _MIN_SIDE) / 2
        my = max(self.max_lat - self.min_lat, _MIN_SIDE) / 2
        cx, cy = (self.min_lon + self.max_lon) / 2, (self.min_lat + self.max_lat) / 2
        return Extent.in_wgs84(cx - mx, cy - my, cx + mx, cy + my)


class ProjectSummaryQueryService:

    def __init__(self, projects: ProjectQueryService, rasters: ProjectRasters,
                 vectors: VectorLayerQueryService, extractor: ReportExtractor,
                 division: PoliticalDivision, t: Translator) -> None:
        self._projects = projects
        self._rasters = rasters
        self._vectors = vectors
        self._extractor = extractor
        self._division = division
        self._t = t

    def summary(self, project_id: int) -> dict[str, Any]:
        project = self._projects.require(project_id)
        layers = self._rasters.layers_of_project(project_id)
        vectors = self._vectors.of_project(project_id)
        envelope = self._rasters.envelope_of_project(project_id)
        try:
            flights = self._extractor.flights(project_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("The flights of project %s could not be queried: %s", project_id, exc)
            flights = None

        area = None
        if envelope is not None:
            e = envelope
            area = _Area(e.min_lon, e.min_lat, e.max_lon, e.max_lat, e.center_lon, e.center_lat,
                         "LAYERS")
        elif vectors:
            # Without rasters, the KML features say where the flight was.
            b = [v.bounds for v in vectors]
            area = _Area(min(x.min_lon for x in b), min(x.min_lat for x in b),
                         max(x.max_lon for x in b), max(x.max_lat for x in b),
                         (min(x.min_lon for x in b) + max(x.max_lon for x in b)) / 2,
                         (min(x.min_lat for x in b) + max(x.max_lat for x in b)) / 2, "LAYERS")
        elif flights:
            for f in flights:
                if f.get("reportStatus") == "READY":
                    b = self._extractor.bounding_box(f["flightId"])
                    if b:
                        area = _Area(b["minLon"], b["minLat"], b["maxLon"], b["maxLat"],
                                     (b["minLon"] + b["maxLon"]) / 2,
                                     (b["minLat"] + b["maxLat"]) / 2, "REPORT")
                        break

        location = None
        if area is not None:
            found = self._division.locate(area.as_extent())
            location = {"departments": found.departments, "provinces": found.provinces,
                        "description": self._describe(found), "centerLon": area.center_lon,
                        "centerLat": area.center_lat, "origin": area.origin,
                        "attribution": self._division.attribution()}

        by_type = self._count_by_type(layers)
        if vectors:
            by_type.append({"type": _KML, "label": self._t("summary.kml.label"),
                            "count": len(vectors)})
        published = len(layers) + len(vectors)
        area_ha = (Decimal(repr(envelope.area_ha)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                   if envelope else None)
        resolutions = [layer.gsd_cm for layer in layers if layer.gsd_cm is not None]
        resolution = min(resolutions) if resolutions else None
        statuses = [f.get("reportStatus") for f in (flights or [])]
        chat = self._chat_state(flights)
        text = self._write(project.name, published, by_type, location, area, area_ha,
                           resolution, chat)
        return {
            "projectId": project_id, "name": project.name, "location": location,
            "extent": None if area is None else {"minLon": area.min_lon, "minLat": area.min_lat,
                                                 "maxLon": area.max_lon, "maxLat": area.max_lat},
            "areaHa": area_ha, "layers": published, "layersByType": by_type,
            "resolutionCm": resolution, "flights": len(flights or []),
            "readyReports": statuses.count("READY"),
            "processingReports": statuses.count("PENDING") + statuses.count("PROCESSING"),
            "failedReports": statuses.count("FAILED"),
            "chat": chat, "text": text,
        }

    def _describe(self, location: AdministrativeLocation) -> str:
        if not location.is_known:
            return ""
        t = self._t
        number = "one" if len(location.departments) == 1 else "other"
        departments = t.join(location.departments)
        if not location.provinces:
            return t(f"location.departments-only.{number}", departments=departments)
        provinces = t(f"location.province.{'one' if len(location.provinces) == 1 else 'other'}",
                      provinces=t.join(location.provinces))
        return t("location.with-provinces", provinces=provinces,
                 departments=t(f"location.department.{number}", departments=departments))

    def _count_by_type(self, layers: list[ProjectLayer]) -> list[dict[str, Any]]:
        result = []
        for product in ProductType:
            count = sum(1 for layer in layers if ProductType.parse(layer.product_type) is product)
            if count:
                result.append({"type": product.name, "label": self._t(product.label.code),
                               "count": count})
        return result

    def _breakdown(self, by_type: list[dict[str, Any]]) -> str:
        return self._t.join([f"{t['count']} {self._type_name(t['type'], t['count'])}"
                             for t in by_type])

    def _type_name(self, type_: str, count: int) -> str:
        if type_ == _KML:
            return self._t(f"summary.kml.{'one' if count == 1 else 'other'}")
        return self._t(ProductType[type_].name_for(count).code)

    def _chat_state(self, flights: list[dict[str, Any]] | None) -> dict[str, Any]:
        t = self._t
        if flights is None:
            return {"state": "UNAVAILABLE", "available": False,
                    "message": t("summary.chat.unavailable")}
        ready = sum(1 for f in flights if f.get("chatAvailable"))
        processing = sum(1 for f in flights if f.get("reportStatus") in ("PENDING", "PROCESSING")
                         or (f.get("reportStatus") == "READY"
                             and f.get("indexStatus") in (None, "PENDING", "INDEXING")))
        failed = sum(1 for f in flights if f.get("reportStatus") == "FAILED"
                     or f.get("indexStatus") == "FAILED")
        if ready > 0:
            return {"state": "AVAILABLE", "available": True,
                    "message": t("summary.chat.available.one") if ready == 1
                    else t("summary.chat.available.other", count=ready)}
        if processing > 0:
            return {"state": "PROCESSING", "available": False,
                    "message": t("summary.chat.processing")}
        if failed > 0:
            return {"state": "ERROR", "available": False, "message": t("summary.chat.error")}
        return {"state": "NO_REPORT", "available": False, "message": t("summary.chat.no-report")}

    def _write(self, name, layers, by_type, location, area, area_ha, resolution, chat) -> str:
        t = self._t
        located = bool(location and location["description"])
        if layers == 0:
            text = t("summary.no-layers", name=name)
            if located:
                text += t("summary.report-locates", location=location["description"])
            text += "."
        else:
            text = t(f"summary.layers.{'one' if layers == 1 else 'other'}", name=name, count=layers,
                     breakdown=self._breakdown(by_type))
            if located:
                text += t("summary.over", location=location["description"])
            elif area is not None:
                text += t("summary.outside-peru")
            text += "."
            if area_ha is not None:
                text += (t("summary.area-tiny", minimum=t.number(Decimal("0.01")))
                         if area_ha < Decimal("0.01")
                         else t("summary.area", area=t.number(area_ha)))
                if resolution is not None:
                    text += t("summary.resolution", resolution=t.number(resolution))
                text += "."
        return text + " " + chat["message"]
