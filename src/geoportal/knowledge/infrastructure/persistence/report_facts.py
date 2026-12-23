"""Counts of the registered report, to check the answers of the chat."""

from __future__ import annotations

from geoportal.knowledge.domain.verification import ReportFigures
from geoportal.reports.domain.model.value_objects import PALM_SPECIES
from geoportal.shared.infrastructure.database import Connections


class SqlReportFacts:
    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def figures(self, flight_id: int) -> ReportFigures:
        with self._connection() as conn:
            counts = {r["fact_key"]: int(r["numeric_value"]) for r in conn.execute(
                "SELECT fact_key, numeric_value FROM rag.summary_facts "
                "WHERE flight_id = %s AND fact_key = ANY(%s)",
                (flight_id, ["palms_total", *(f"palms_{k}" for k in PALM_SPECIES)])).fetchall()}
            photos = conn.execute("SELECT image_index, palms FROM rag.image_results "
                                  "WHERE flight_id = %s", (flight_id,)).fetchall()
        return ReportFigures(counts.pop("palms_total", None),
                             {k.removeprefix("palms_"): n for k, n in counts.items()},
                             {r["image_index"]: r["palms"] for r in photos})
