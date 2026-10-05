from __future__ import annotations

from pathlib import Path

import pytest

from geoportal.contextos.reportes.infrastructure.parser import parsear
from geoportal.contextos.reportes.infrastructure.parser.modelos import Reporte

FIXTURES = Path(__file__).parent / "fixtures"
PARINARI_V4 = FIXTURES / "parinari-z1-v4.pdf"


@pytest.fixture(scope="session")
def reporte() -> Reporte:
    """El fixture real, parseado UNA vez para toda la sesión.

    Abrir el PDF cuesta ~1 s; hacerlo por test convertiría la suite en algo que
    nadie ejecuta al guardar.
    """
    return parsear(PARINARI_V4)


@pytest.fixture(scope="session")
def por_indice(reporte: Reporte) -> dict[int, object]:
    return {i.image_index: i for i in reporte.image_results}
