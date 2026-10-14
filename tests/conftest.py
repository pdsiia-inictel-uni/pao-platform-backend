from __future__ import annotations

from pathlib import Path

import pytest

from geoportal.reports.infrastructure.parser import ParsedReport, parse

FIXTURES = Path(__file__).parent / "fixtures"
PARINARI_V4 = FIXTURES / "parinari-z1-v4.pdf"


@pytest.fixture(scope="session")
def report() -> ParsedReport:
    """The real fixture, parsed ONCE for the whole session.

    Opening the PDF costs ~1 s; doing it per test would turn the suite into
    something nobody runs on save.
    """
    return parse(PARINARI_V4)


@pytest.fixture(scope="session")
def by_index(report: ParsedReport) -> dict[int, object]:
    return {i.image_index: i for i in report.image_results}
