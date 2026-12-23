"""Chat about a report, with test doubles."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from geoportal.knowledge.application.chat import ReportChatService, allowed_figures
from geoportal.knowledge.application.outbound_services import Hit
from geoportal.knowledge.domain.verification import (
    ReportFigures,
    misattributed_figures,
    photos_asked,
)
from geoportal.shared.application.exceptions import ModelUnavailable
from geoportal.shared.infrastructure.i18n import RequestTranslator

FIGURES = ReportFigures(75, {"huasai": 56, "ungurahui": 4, "aguaje": 15}, {4: 11, 10: 32})
INVENTORY = Hit(1, "INVENTORY", "Inventario de palmeras por especie",
                "Huasaí (Euterpe precatoria): 56 palmeras; Aguaje (Mauritia flexuosa): 15 palmeras; "
                "Ungurahui (Oenocarpus bataua): 4 palmeras. Total del vuelo: 75 palmeras.", None, {}, 0.3)
PHOTO = Hit(2, "IMAGE", "Imagen 4", "Foto (imagen) con ID 4. Palmeras del inventario que aparecen en "
            "esta foto: 11. Coordenada GPS: latitud -8,593932, longitud -74,697.", 4,
            {"lat": -8.593932, "lon": -74.697}, 0.4)
FAR = Hit(3, "FLIGHT", "Dron", "irrelevant text", None, {}, 0.9)


class _Embeddings:
    def of_query(self, question):
        return [0.0]


class _Index:
    def __init__(self, hits, named=()):
        self.hits, self._named = hits, list(named)

    def search(self, flight_id, vector, k):
        return self.hits[:k]

    def named(self, flight_id, vector, photos, files, *, species):
        return self._named


class _Writer:
    def __init__(self, text=None):
        self.text = text

    def write(self, system, user):
        if self.text is None:
            raise ModelUnavailable("off")
        return self.text


class _Judge:
    def __init__(self, objection=None, fails=False):
        self._objection, self.fails, self.asked = objection, fails, 0

    def objection(self, system, user):
        self.asked += 1
        if self.fails:
            raise ModelUnavailable("off")
        return self._objection


class _Conversations:
    def __init__(self):
        self.messages = []

    def ensure_session(self, p, f, s):
        return 7

    def history(self, s, n):
        return []

    def record(self, s, role, content, **extra):
        self.messages.append((role, content, extra.get("source_type")))


def _converse(hits, text=None, language="es", judge=None, named=(), question="¿cuántas palmeras hay?"):
    conversations = _Conversations()
    service = ReportChatService(_Embeddings(), _Index(hits, named),
                                SimpleNamespace(figures=lambda _: FIGURES), _Writer(text),
                                judge or _Judge(), conversations,
                                lambda p, f: {"flightCode": "prueba01"}, RequestTranslator, 6, 0.65)
    events = list(service.converse(1, "prueba01", question, 7, language))
    return dict(events)["result"], [n for n, _ in events], conversations


def test_without_close_fragments_the_model_is_not_called():
    r, order, conversations = _converse([FAR])
    assert r["answer"] == "Esa información no está en el reporte." and r["sourceType"] == "NO_CONTEXT"
    assert order == ["session", "sources", "result", "done"]
    assert conversations.messages[-1][2] == "NO_CONTEXT"
    assert _converse([FAR], language="en")[0]["answer"] == "That information is not in the report."


def test_a_denial_of_the_model_is_not_a_report_answer():
    judge = _Judge()
    r, _, _ = _converse([INVENTORY], "La información no está en el reporte.", judge=judge)
    assert r["answer"] == "Esa información no está en el reporte."
    assert r["sourceType"] == "NO_CONTEXT" and r["verified"] and not r["sources"] and not judge.asked


def test_a_wrong_figure_in_the_question_gets_the_right_one():
    r, _, _ = _converse([INVENTORY, PHOTO], "Esa información no está en el reporte.",
                        question="¿Es verdad que hay 56 aguajes?")
    assert r["answer"].startswith("El reporte no indica esa cifra") and "15 palmeras" in r["answer"]
    assert r["sourceType"] == "SEMANTIC" and len(r["sources"]) == 1


def test_verified_answer_with_citation_and_map():
    r, _, _ = _converse([INVENTORY, PHOTO], "La imagen 4 tiene 11 palmeras [F2].")
    assert r["verified"] and [s["ref"] for s in r["sources"]] == ["F1", "F2"]
    assert r["data"] == [{"lat": -8.593932, "lon": -74.697, "image_index": 4}]


def test_what_the_question_names_goes_first_and_once():
    r, _, _ = _converse([INVENTORY, PHOTO], "La imagen 4 tiene 11 palmeras [F1].", named=[PHOTO])
    assert [s["title"] for s in r["sources"]] == ["Imagen 4", "Inventario de palmeras por especie"]


@pytest.mark.parametrize(("text", "language", "reason"), [
    ("Hay 73 aguajes [F1].", "es", "73"),
    ("Hay 56 aguajes [F1].", "es", "no les corresponde"),
    ("Sí, hay 500 aguajes [F1].", "es", "500"),
    ("There are 15 huasaí palms [F1].", "en", "does not give them"),
    ("Hay aproximadamente 75 palmeras [F1].", "es", "aproximado"),
    ("", "es", "vacío"),
    (None, "en", "not available"),
])
def test_a_wrong_answer_is_replaced_by_the_passages(text, language, reason):
    judge = _Judge()
    r, _, _ = _converse([INVENTORY], text, language, judge, question="¿hay 500 aguajes?")
    assert not r["verified"] and reason in r["fallbackReason"]
    assert "56 palmeras" in r["answer"]
    assert not judge.asked  # the exact checks are enough


def test_the_judge_stops_what_has_no_figures():
    text = "Los aguajes están sanos y dan fruto [F1]."
    r, _, _ = _converse([INVENTORY], text, judge=_Judge("health is not in the fragments"))
    assert not r["verified"] and "no respalda" in r["fallbackReason"] and "sanos" not in r["answer"]
    # Without a judge nothing is taken as good.
    assert not _converse([INVENTORY], text, judge=_Judge(fails=True))[0]["verified"]


@pytest.mark.parametrize("text", [
    "Hay 56 palmeras de huasaí, 15 palmeras de aguaje y 4 palmeras de ungurahui [F1]. El total de palmeras es 75 [F4].",
    "Palmeras de aguaje del vuelo prueba01 son 15 [F2].",
    "- **Aguaje**: 15\n- **Huasaí** (Euterpe precatoria): 56",
    "La especie menos abundante es el Ungurahui (Oenocarpus bataua) con 4 palmeras [F1].",
    "La foto con más palmeras es la ID 10, con 32 palmeras [F1].",
    "En la imagen 10 hay 32 palmeras en total [F1].",
    "En la imagen 4 (DJI_20251211120250_0005_V.JPG) del vuelo prueba01 aparecen 11 palmeras.",
    "There are 56 huasaí palms and 15 aguaje palms, out of a total of 75 palms.",
    "El aguaje aparece en un vuelo de 1,26 ha.",
])
def test_figures_given_to_what_they_belong(text):
    assert misattributed_figures(text, FIGURES) == []


@pytest.mark.parametrize(("text", "wrong"), [
    ("Hay 56 aguajes y 15 huasaí.", ["56", "15"]),
    ("Aguaje: 56 palmeras", ["56"]),
    ("El total de palmeras es 56.", ["56"]),
    ("Hay 15 palmeras en total.", ["15"]),
    ("La imagen 4 tiene 32 palmeras.", ["32"]),
    ("En la imagen 10 hay 32 aguajes.", ["32"]),
    ("There are 4 aguaje palms.", ["4"]),
])
def test_figures_given_to_something_else(text, wrong):
    assert misattributed_figures(text, FIGURES) == wrong


def test_thousands_are_the_same_figure_in_both_notations():
    figures = ReportFigures(2576, {"aguaje": 2576})
    for text in ("Hay 2 576 palmeras de aguaje.", "There are 2,576 aguaje palms.", "Aguaje: 2576"):
        assert misattributed_figures(text, figures) == []


def test_the_photos_of_a_question():
    assert photos_asked("¿Cuántas palmeras hay en la imagen 4?").ids == {4}
    assert photos_asked("compara las fotos 3, 5 y 12").ids == {3, 5, 12}
    assert photos_asked("How many palms in photo number 7?").ids == {7}
    assert photos_asked("foto con ID 9").ids == {9}
    assert photos_asked("la foto DJI_0005_V.JPG").files == {"dji_0005_v.jpg"}
    assert not photos_asked("¿hay 500 aguajes en las 10 fotos?").ids


def test_the_figures_of_the_question_are_not_evidence():
    allowed = allowed_figures("¿hay 500 aguajes en la imagen 25?", [PHOTO])
    assert {Decimal("-8.593932"), Decimal(4), Decimal(11), Decimal(25)} <= allowed
    assert Decimal(500) not in allowed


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
