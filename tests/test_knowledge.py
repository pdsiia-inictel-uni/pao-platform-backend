"""Chat about a report, with test doubles."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from geoportal.knowledge.application.command_services import (
    ReportChatService,
    allowed_figures,
)
from geoportal.knowledge.application.outbound_services import Hit
from geoportal.shared.application.exceptions import ModelUnavailable
from geoportal.shared.infrastructure.i18n import RequestTranslator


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
            "Árboles de aguaje estimados del vuelo parinari-z1-v4: 2 576.", None, {}, 0.3)
IMAGE = Hit(2, "IMAGE", "Imagen 15", "Imagen con ID 15 … 3 árboles. Coordenada GPS: latitud "
            "-4,614287, longitud -74,491552.", 15, {"lat": -4.614287, "lon": -74.491552}, 0.4)
FAR = Hit(3, "SUMMARY", "Dron", "irrelevant text", None, {}, 0.9)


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


# --- progress of the indexing --------------------------------------------------------------
class TestIndexingProgress:
    @staticmethod
    def _index(monkeypatch, of_documents):
        from geoportal.knowledge.application import command_services as module

        marks: list[str] = []
        progress = module.IndexingProgress()
        monkeypatch.setattr(module, "build_fragments", lambda *_: list(range(40)))
        source = SimpleNamespace(load=lambda _: None,
                                 mark_index=lambda _, status, *a, **k: marks.append(status))
        module.ReportIndexer(
            source, SimpleNamespace(of_documents=lambda batch: of_documents(progress, batch)),
            SimpleNamespace(replace=lambda *_: None), None, progress)(1, 7, 3)
        return marks, progress

    def test_it_advances_and_is_forgotten_at_the_end(self, monkeypatch):
        seen = []

        def of_documents(progress, batch):
            seen.append(progress.percent(7))
            return [[0.0]] * len(batch)

        marks, progress = self._index(monkeypatch, of_documents)
        assert marks == ["INDEXING", "READY"]
        assert seen == [0, 80]
        assert progress.percent(7) is None

    def test_a_failure_does_not_leave_it_hanging(self, monkeypatch):
        def of_documents(*_):
            raise RuntimeError("model down")

        marks, progress = self._index(monkeypatch, of_documents)
        assert marks == ["INDEXING", "FAILED"] and progress.percent(7) is None
