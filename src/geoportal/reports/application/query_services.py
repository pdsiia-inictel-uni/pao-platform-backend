
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from geoportal.projects.application.query_services import ProjectQueryService
from geoportal.reports.application.outbound_services import (
    ProjectFlights,
    ReportExtractor,
)
from geoportal.reports.domain.exceptions import ChatUnavailable, FlightNotFound
from geoportal.reports.domain.model.value_objects import FlightReference
from geoportal.reports.domain.services import chat_unavailable_reason
from geoportal.shared.application.i18n import Translator
from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import Extent
from geoportal.territory.domain.model.value_objects import AdministrativeLocation
from geoportal.territory.domain.repositories import PoliticalDivision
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
                 extractor: ReportExtractor) -> None:
        self._projects = projects
        self._context = context
        self._extractor = extractor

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

    def require_chat_available(self, project_id: int, flight_id: int) -> dict[str, Any]:
        status = self.status(project_id, flight_id)
        if not status["chatAvailable"]:
            reason: Message = status["chatReason"]
            raise ChatUnavailable(reason.code, **reason.params)
        return status


_MIN_SIDE = 1e-5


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

    def __init__(self, projects: ProjectQueryService,
                 vectors: VectorLayerQueryService, extractor: ReportExtractor,
                 division: PoliticalDivision, t: Translator) -> None:
        self._projects = projects
        self._vectors = vectors
        self._extractor = extractor
        self._division = division
        self._t = t

    def summary(self, project_id: int) -> dict[str, Any]:
        project = self._projects.require(project_id)
        vectors = self._vectors.of_project(project_id)
        try:
            flights = self._extractor.flights(project_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("The flights of project %s could not be queried: %s", project_id, exc)
            flights = None

        area = None
        if vectors:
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

        statuses = [f.get("reportStatus") for f in (flights or [])]
        chat = self._chat_state(flights)
        text = self._write(project.name, len(vectors), location, area, chat)
        return {
            "projectId": project_id, "name": project.name, "location": location,
            "extent": None if area is None else {"minLon": area.min_lon, "minLat": area.min_lat,
                                                 "maxLon": area.max_lon, "maxLat": area.max_lat},
            "layers": len(vectors), "flights": len(flights or []),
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

    def _write(self, name, layers, location, area, chat) -> str:
        t = self._t
        located = bool(location and location["description"])
        if layers == 0:
            text = t("summary.no-layers", name=name)
            if located:
                text += t("summary.report-locates", location=location["description"])
        else:
            text = t("summary.with-layer", name=name)
            if located:
                text += t("summary.over", location=location["description"])
            elif area is not None:
                text += t("summary.outside-peru")
        text += "."
        return text + " " + chat["message"]
