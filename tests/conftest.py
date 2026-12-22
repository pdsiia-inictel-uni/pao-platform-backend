from __future__ import annotations

from pathlib import Path

import pytest

from geoportal.knowledge.domain.model.fragments import Fact, ImageRow, ReportToIndex
from geoportal.knowledge.domain.services import build_fragments
from geoportal.reports.domain.model.flight_report import FlightReport
from geoportal.reports.infrastructure.telepalma_report import SECTION_OF, TelepalmaReportReader
from geoportal.shared.infrastructure.i18n import RequestTranslator

FIXTURES = Path(__file__).parent / "fixtures"
#: Real flight of 18 photos (2 of them damaged): its data and the KML of the same run.
REPORT = FIXTURES / "telepalma-prueba-z1-v1.json"
LAYER = FIXTURES / "telepalma-prueba-z1-v1.kml"


@pytest.fixture(scope="session")
def report() -> FlightReport:
    return TelepalmaReportReader().read(REPORT.read_bytes())


@pytest.fixture(scope="session")
def fragments(report):
    # The report is written in Spanish: so are its fragments.
    return build_fragments(ReportToIndex(
        flight_code=report.flight_code, zone=report.zone, version=report.version,
        captured_on=report.captured_on, source_folder=report.source_folder,
        generated_at=report.generated_at, file_name="datos_vuelo.json",
        facts=[Fact(f.key, SECTION_OF[f.key], f.value, f.number, f.unit) for f in report.facts],
        images=[ImageRow(p.index, p.filename, p.palms, p.lat, p.lon) for p in report.photos],
    ), RequestTranslator("es"))
