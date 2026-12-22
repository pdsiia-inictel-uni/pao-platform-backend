"""What is indexed of a report: the rows extracted in `rag` and, if it is not of Telepalma, its text."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pdfplumber

from geoportal.knowledge.domain.model.fragments import Fact, ImageRow, ReportKind, ReportToIndex
from geoportal.reports.infrastructure.parser import telepalma, template
from geoportal.shared.infrastructure.database import Connections


SECTION_OF = {**template.SECTION_OF, **telepalma.SECTION_OF}


def page_texts(path: Path) -> list[str]:
    with pdfplumber.open(path) as pdf:
        return [(page.extract_text() or "") for page in pdf.pages]


class SqlReportSource:
    """Implements `ReportSource`."""

    def __init__(self, connection: Connections, absolute: Callable[[str], Path]) -> None:
        self._connection = connection
        self._absolute = absolute

    def load(self, report_id: int) -> ReportToIndex:
        with self._connection() as conn:
            r = conn.execute(
                """
                SELECT r.file_path, r.filename, r.generated_at, r.flight_id,
                       r.template_version, r.page_count, r.raw_text,
                       f.code, f.zone, f.version, f.captured_on, f.source_folder
                  FROM rag.reports r JOIN flights f ON f.id = r.flight_id
                 WHERE r.id = %s
                """, (report_id,)).fetchone()
            if r is None:
                raise LookupError(f"report {report_id} does not exist")
            facts = conn.execute(
                "SELECT fact_key, fact_value, numeric_value, unit, confidence, raw_source_text "
                "FROM rag.summary_facts WHERE report_id = %s ORDER BY id", (report_id,)).fetchall()
            images = conn.execute(
                """
                SELECT image_index, filename, is_selected, status, coverage_pct, area_m2,
                       tree_count, ST_Y(geom) AS lat, ST_X(geom) AS lon
                  FROM rag.image_results WHERE report_id = %s ORDER BY image_index
                """, (report_id,)).fetchall()
            files = conn.execute(
                "SELECT asset_type, filename FROM rag.report_assets WHERE report_id = %s "
                "ORDER BY asset_type", (report_id,)).fetchall()
        inventory = telepalma.is_telepalma(r["template_version"])
        page_of = telepalma.pages_of(r["raw_text"]) if inventory else {}
        return ReportToIndex(
            flight_code=r["code"], zone=r["zone"], version=r["version"],
            captured_on=r["captured_on"], source_folder=r["source_folder"],
            generated_at=r["generated_at"], file_name=r["filename"],
            # The data of Telepalma is complete and exact: the text of its pages would only repeat it.
            pages=[""] * r["page_count"] if inventory
            else page_texts(self._absolute(r["file_path"])),
            kind=ReportKind.TELEPALMA if inventory else ReportKind.AGUAJAL,
            page_of=page_of,
            facts=[Fact(f["fact_key"], SECTION_OF.get(f["fact_key"], "parameters"),
                        f["fact_value"], f["numeric_value"], f["unit"], f["confidence"] > 0,
                        f["raw_source_text"],
                        page_of.get(telepalma.PAGE_OF.get(f["fact_key"], "")) if inventory else None)
                   for f in facts],
            images=[ImageRow(i["image_index"], i["filename"], i["is_selected"], i["status"],
                             i["coverage_pct"], i["area_m2"], i["tree_count"], i["lat"], i["lon"])
                    for i in images],
            files={a["asset_type"]: a["filename"] for a in files},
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
