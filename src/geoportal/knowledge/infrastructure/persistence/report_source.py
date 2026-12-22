"""What is indexed of a report: the rows registered in `rag`."""

from __future__ import annotations

from geoportal.knowledge.domain.model.fragments import Fact, ImageRow, ReportToIndex
from geoportal.reports.infrastructure.telepalma_report import SECTION_OF
from geoportal.shared.infrastructure.database import Connections


class SqlReportSource:
    """Implements `ReportSource`."""

    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def load(self, report_id: int) -> ReportToIndex:
        with self._connection() as conn:
            r = conn.execute(
                """
                SELECT r.filename, r.generated_at,
                       f.code, f.zone, f.version, f.captured_on, f.source_folder
                  FROM rag.reports r JOIN flights f ON f.id = r.flight_id
                 WHERE r.id = %s
                """, (report_id,)).fetchone()
            if r is None:
                raise LookupError(f"report {report_id} does not exist")
            facts = conn.execute(
                "SELECT fact_key, fact_value, numeric_value, unit "
                "FROM rag.summary_facts WHERE report_id = %s ORDER BY id", (report_id,)).fetchall()
            images = conn.execute(
                """
                SELECT image_index, filename, tree_count, ST_Y(geom) AS lat, ST_X(geom) AS lon
                  FROM rag.image_results WHERE report_id = %s ORDER BY image_index
                """, (report_id,)).fetchall()
        return ReportToIndex(
            flight_code=r["code"], zone=r["zone"], version=r["version"],
            captured_on=r["captured_on"], source_folder=r["source_folder"],
            generated_at=r["generated_at"], file_name=r["filename"],
            facts=[Fact(f["fact_key"], SECTION_OF[f["fact_key"]], f["fact_value"],
                        f["numeric_value"], f["unit"]) for f in facts],
            images=[ImageRow(i["image_index"], i["filename"], i["tree_count"], i["lat"], i["lon"])
                    for i in images],
        )

    def mark_index(self, report_id: int, status: str, error: str | None = None,
                   fragments: int | None = None) -> None:
        with self._connection() as conn:
            conn.execute(
                """
                UPDATE rag.reports
                   SET index_status = %s, index_error = %s, fragment_count = %s,
                       indexed_at = CASE WHEN %s = 'READY' THEN now() ELSE indexed_at END
                 WHERE id = %s
                """, (status, error, fragments, status, report_id))
