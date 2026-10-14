"""Queries of the reports context: flights, report status, validation, layers
and the project summary."""

from __future__ import annotations

import logging
import re
import threading
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.reports.application.outbound_services import (
    ProjectFlights,
    ProjectLayer,
    ProjectRasters,
    ReportExtractor,
    SummaryWriter,
)
from geoportal.reports.domain.exceptions import ChatUnavailable, FlightNotFound
from geoportal.reports.domain.model.value_objects import FlightReference
from geoportal.reports.domain.services import chat_unavailable_reason, compare_with_layers
from geoportal.shared.application.exceptions import ServiceUnavailable
from geoportal.shared.application.i18n import Translator
from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import Extent
from geoportal.territory.domain.model.value_objects import AdministrativeLocation
from geoportal.territory.domain.repositories import PoliticalDivision
from geoportal.uploads.domain.model.value_objects import DataType, ProductType

log = logging.getLogger(__name__)


def facts_with_labels(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Adds the translatable label of each fact (its key is `key` or `factKey`)."""
    return [{**f, "label": Message.of(f"fact.{f.get('key') or f.get('factKey')}")} for f in facts]


def warnings_as_messages(warnings: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Stored warnings (`{code, message: {code, params}, detail}`) with their message
    ready to be written in the language of the request."""
    result = []
    for w in warnings or []:
        message = w.get("message")
        if isinstance(message, dict) and "code" in message:
            message = Message.from_dict(message)
        result.append({"code": w.get("code"), "message": message, "detail": w.get("detail") or {}})
    return result


class FlightContext:
    """Checks in the database that the flight belongs to the project.

    Without this, asking for flight 7 with project 42 would return data of
    project 3. With it, it returns 404: a foreign flight and a non-existing one
    are indistinguishable from the outside.
    """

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

    def summary(self, project_id: int, flight_id: int) -> dict[str, Any]:
        flight = self._context.require(project_id, flight_id)
        facts = self._extractor.facts(flight.id)
        if not facts:
            raise FlightNotFound("flight.no-report", flight=flight.code)
        return {"flightId": flight.id, "flightCode": flight.code,
                "facts": facts_with_labels(facts),
                "assets": [{"assetType": k, "filename": v}
                           for k, v in self._extractor.assets(flight.id).items()],
                "bbox": self._extractor.bounding_box(flight.id)}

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


# ---------------------------------------------------------------------------
#  Project summary
# ---------------------------------------------------------------------------
_MAX_CACHED = 200
_MODEL_WAIT = 30.0
_MIN_SIDE = 1e-5
_MIN_PLACE_LENGTH = 4
_DISTRICT = re.compile(r"\b(?:distritos?|districts?)\b")


def _without_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text)
                   if unicodedata.category(c) != "Mn").lower()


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
    """Answers «what is this?» also for a project WITHOUT a report: without
    extracted data there is nothing to chat about, but the layers do tell where
    the flight was. The card comes from the database at once; the prose is
    written by the model separately, verified and, if it does not pass, the
    deterministic text of the system is delivered instead."""

    def __init__(self, projects: ProjectQueryService, rasters: ProjectRasters,
                 extractor: ReportExtractor, division: PoliticalDivision,
                 writer: SummaryWriter, t: Translator) -> None:
        self._projects = projects
        self._rasters = rasters
        self._extractor = extractor
        self._division = division
        self._writer = writer
        self._t = t
        self._narratives: dict[tuple[str, str], dict[str, Any]] = {}
        # A single summary at a time in the model: on CPU, two simultaneous
        # writings take as long as two in a row, but they block the chat.
        self._model = threading.Semaphore(1)

    def summary(self, project_id: int) -> dict[str, Any]:
        project = self._projects.require(project_id)
        layers = self._rasters.layers_of_project(project_id)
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
        area_ha = (Decimal(repr(envelope.area_ha)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                   if envelope else None)
        resolutions = [layer.gsd_cm for layer in layers if layer.gsd_cm is not None]
        resolution = min(resolutions) if resolutions else None
        statuses = [f.get("reportStatus") for f in (flights or [])]
        chat = self._chat_state(flights)
        text = self._write(project.name, len(layers), by_type, location, area, area_ha,
                           resolution, chat)
        return {
            "projectId": project_id, "name": project.name, "location": location,
            "extent": None if area is None else {"minLon": area.min_lon, "minLat": area.min_lat,
                                                 "maxLon": area.max_lon, "maxLat": area.max_lat},
            "areaHa": area_ha, "layers": len(layers), "layersByType": by_type,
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
        return self._t.join([
            f"{t['count']} {self._t(ProductType[t['type']].name_for(t['count']).code)}"
            for t in by_type])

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

    # --- narrative --------------------------------------------------------------
    def narrative(self, project_id: int) -> dict[str, Any]:
        summary = self.summary(project_id)
        key = (self._t.language, summary["text"])
        if key in self._narratives:
            return self._narratives[key]
        if not self._model.acquire(timeout=_MODEL_WAIT):
            return self._from_system(summary, Message.of("narrative.reason.model-busy"))
        try:
            if key in self._narratives:
                return self._narratives[key]
            written = self._writer.write(self._facts(summary), summary["text"], self._t.language)
            if not written.from_model or not written.verified:
                return self._from_system(summary, written.reason)
            foreign = self.foreign_place(written.text, summary)
            if foreign:
                log.info("The narrative of project %s names «%s», which is not in its data",
                         project_id, foreign)
                return self._from_system(summary, Message.of("narrative.reason.foreign-place"))
            narrative = {"text": written.text, "author": "MODEL", "verified": True, "reason": None}
            if len(self._narratives) >= _MAX_CACHED:
                self._narratives.clear()
            self._narratives[key] = narrative
            return narrative
        except ServiceUnavailable as exc:
            log.warning("The narrative of project %s could not be written: %s", project_id, exc)
            return self._from_system(summary, Message.of("narrative.reason.model-unavailable"))
        finally:
            self._model.release()

    @staticmethod
    def _from_system(summary: dict[str, Any], reason: Message | str | None) -> dict[str, Any]:
        if isinstance(reason, str):
            reason = Message.of(reason)
        return {"text": summary["text"], "author": "SYSTEM", "verified": True, "reason": reason}

    def _facts(self, s: dict[str, Any]) -> dict[str, Any]:
        t = self._t
        loc = s["location"]
        return {
            "project": s["name"],
            "layers": s["layers"],
            "layer_types": self._breakdown(s["layersByType"]) if s["layersByType"]
            else t("summary.facts.none"),
            "location": loc["description"] if loc and loc["description"]
            else t("summary.facts.unknown"),
            "area_ha": t.number(s["areaHa"]) if s["areaHa"] is not None
            else t("summary.facts.not-applicable"),
            "finest_resolution_cm_per_pixel": (t.number(s["resolutionCm"])
                                               if s["resolutionCm"] is not None
                                               else t("summary.facts.not-applicable")),
            "flights_with_processed_report": s["readyReports"],
            "chat": t("summary.facts.available") if s["chat"]["available"]
            else t("summary.facts.unavailable"),
            "chat_state": s["chat"]["message"],
        }

    def foreign_place(self, text: str, summary: dict[str, Any]) -> str | None:
        """A place of Peru named by the model that is NOT in the data."""
        normal = _without_accents(text)
        project_name = _without_accents(summary["name"])
        allowed: set[str] = set()
        if summary["location"]:
            allowed |= {_without_accents(n) for n in summary["location"]["departments"]}
            allowed |= {_without_accents(n) for n in summary["location"]["provinces"]}
        for place in self._division.known_names():
            candidate = _without_accents(place)
            if (len(candidate) < _MIN_PLACE_LENGTH or candidate in allowed
                    or candidate in project_name):
                continue
            if re.search(r"(?<![^\W\d_])" + re.escape(candidate) + r"(?![^\W\d_])", normal):
                return place
        return "district" if _DISTRICT.search(normal) else None
