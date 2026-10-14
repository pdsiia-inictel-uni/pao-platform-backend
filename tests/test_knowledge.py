"""Semantic search: cutting of the real report and chat with test doubles."""

from __future__ import annotations

from decimal import Decimal

import pytest

from geoportal.knowledge.application.command_services import (
    ReportChatService,
    allowed_figures,
)
from geoportal.knowledge.application.outbound_services import Hit
from geoportal.knowledge.domain.model.fragments import Fact, ImageRow, ReportToIndex
from geoportal.knowledge.domain.services import build_fragments, chunk
from geoportal.knowledge.infrastructure.persistence.report_source import page_texts
from geoportal.reports.infrastructure.parser.template import SECTION_OF
from geoportal.shared.application.exceptions import ModelUnavailable
from geoportal.shared.infrastructure.i18n import RequestTranslator

from .conftest import PARINARI_V4


@pytest.fixture(scope="module")
def fragments(report):
    f = report.flight
    data = ReportToIndex(
        flight_code=f.flight_code, zone=f.zone, version=f.version, captured_on=f.capture_date,
        source_folder=f.source_folder, generated_at=report.generated_at,
        file_name="report.pdf", pages=page_texts(PARINARI_V4),
        facts=[Fact(s.fact_key, SECTION_OF[s.fact_key], s.fact_value, s.numeric_value, s.unit,
                    s.confidence > 0, s.raw_source_text)
               for s in report.summary_facts],
        images=[ImageRow(i.image_index, i.filename, i.is_selected, i.status, i.coverage_pct,
                         i.area_m2, i.tree_count,
                         float(i.lat) if i.lat is not None else None,
                         float(i.lon) if i.lon is not None else None)
                for i in report.image_results],
        files={a.asset_type: a.filename for a in report.assets})
    # The report is written in Spanish: so are its fragments.
    return build_fragments(data, RequestTranslator("es"))


class TestFragments:
    def test_one_row_per_image(self, fragments):
        images = [f for f in fragments if f.kind == "IMAGE"]
        assert len(images) == 200
        fifteen = next(f for f in images if f.image_index == 15)
        assert "3" in fifteen.text and "-4,614287" in fifteen.text
        assert fifteen.metadata["lat"] == pytest.approx(-4.614287)

    def test_the_corrupted_value_is_declared_unreadable_and_not_rebuilt(self, fragments):
        coverage = next(f for f in fragments if f.metadata.get("key") == "mean_coverage_pct")
        assert "ILEGIBLE" in coverage.text and "pro2c3e,s5a5d %as" in coverage.text
        assert "23,55" not in coverage.text

    def test_a_failed_image_does_not_have_zero(self, fragments):
        failed = next(f for f in fragments if f.kind == "IMAGE" and f.metadata["status"] == "FAILED")
        assert "NO significa cero" in failed.text and "Estado: FALLO" in failed.text

    def test_the_pages_do_not_repeat_the_table(self, fragments):
        pages = [f for f in fragments if f.kind == "PAGE"]
        # The source folder («DJI_…_parinari-z1-v4») may appear; the rows (.JPG) may not.
        assert pages and not any(".JPG" in f.text for f in pages)

    def test_statistics_labelled_as_computed(self, fragments):
        most = next(f for f in fragments if f.title == "Imágenes con más árboles de aguaje")
        assert "CALCULADO POR EL SISTEMA" in most.text and "ID 162" in most.text

    def test_sections_keep_the_report_wording(self, fragments):
        titles = {f.title for f in fragments if f.kind == "SUMMARY"}
        assert {"Resumen del procesamiento", "Resultados globales", "Parámetros usados",
                "Árboles de aguaje estimados"} <= titles

    def test_unique_position(self, fragments):
        assert [f.position for f in fragments] == list(range(len(fragments)))

    def test_chunk_with_overlap(self):
        pieces = chunk("\n".join(f"line {i} " + "x" * 50 for i in range(100)), 500, 120)
        assert len(pieces) > 5 and all(len(p) <= 560 for p in pieces)
        assert pieces[0].splitlines()[-1] in pieces[1]


# --- chat with doubles -----------------------------------------------------------------------
class _Embeddings:
    def of_query(self, question):
        return [0.0]


class _Index:
    def __init__(self, hits):
        self.hits = hits

    def search(self, flight_id, vector, k):
        return self.hits[:k]


class _Writer:
    def __init__(self, text=None, fails=False):
        self.text, self.fails = text, fails

    def stream(self, system, user):
        if self.fails:
            raise ModelUnavailable("off")
        yield from self.text.split(" ")[:1]
        yield " " + " ".join(self.text.split(" ")[1:])


class _Conversations:
    def __init__(self):
        self.messages = []

    def ensure_session(self, p, f, s):
        return 7

    def history(self, s, n):
        return []

    def record(self, s, role, content, **extra):
        self.messages.append((role, content, extra.get("source_type")))


TREES = Hit(1, "SUMMARY", "Árboles de aguaje estimados",
            "Árboles de aguaje estimados del vuelo parinari-z1-v4: 2 576.", None, None, {}, 0.3)
IMAGE = Hit(2, "IMAGE", "Imagen 15", "Imagen con ID 15 … 3 árboles. Coordenada GPS: latitud "
            "-4,614287, longitud -74,491552.", None, 15, {"lat": -4.614287, "lon": -74.491552}, 0.4)
FAR = Hit(3, "PAGE", "Página 1", "irrelevant text", 1, None, {}, 0.9)


def _converse(hits, writer, language="es"):
    conversations = _Conversations()
    service = ReportChatService(_Embeddings(), _Index(hits), writer, conversations,
                                lambda p, f: {"flightCode": "parinari-z1-v4"}, RequestTranslator,
                                6, 0.65)
    events = list(service.converse(1, "parinari-z1-v4", "¿cuántos árboles?", 7, language))
    return dict(events), [n for n, _ in events], conversations


def test_without_close_fragments_the_model_is_not_called():
    events, order, conversations = _converse([FAR], _Writer(fails=True))
    assert events["result"]["answer"] == "Esa información no está en el reporte."
    assert events["result"]["sourceType"] == "NO_CONTEXT"
    assert order == ["session", "sources", "result", "done"]
    assert conversations.messages[-1][2] == "NO_CONTEXT"
    english, _, _ = _converse([FAR], _Writer(fails=True), "en")
    assert english["result"]["answer"] == "That information is not in the report."


def test_verified_answer_with_citation_and_map():
    events, order, _ = _converse([TREES, IMAGE], _Writer("La imagen 15 tiene 3 árboles [F2]."))
    r = events["result"]
    assert r["verified"] and "token" in order
    assert r["data"] == [{"lat": -4.614287, "lon": -74.491552, "image_index": 15}]
    assert [s["ref"] for s in r["sources"]] == ["F1", "F2"]


def test_an_english_answer_with_english_figures_is_verified():
    events, _, _ = _converse([TREES], _Writer("An estimated 2,576 aguaje trees [F1]."), "en")
    assert events["result"]["verified"]


def test_an_invented_figure_is_discarded():
    events, _, _ = _converse([TREES], _Writer("Se estimaron 2 600 árboles [F1]."))
    r = events["result"]
    assert not r["verified"] and "2600" in r["fallbackReason"]
    assert "2 576" in r["answer"]  # the extractive fallback shows the real passage


def test_a_down_model_delivers_the_passages():
    events, _, _ = _converse([TREES], _Writer(fails=True), "en")
    r = events["result"]
    assert not r["verified"] and "not available" in r["fallbackReason"]
    assert "2 576" in r["answer"]


def test_the_numbers_of_the_coordinates_are_allowed():
    allowed = allowed_figures("¿dónde está la imagen 15?", "es", [IMAGE])
    assert {Decimal("-4.614287"), Decimal("-74.491552"), Decimal(15), Decimal(3)} <= allowed
