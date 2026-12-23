"""The real models against the real report: `pytest -m ollama`. To repeat when a model changes."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from geoportal.knowledge.application.chat import ReportChatService
from geoportal.knowledge.application.outbound_services import Hit
from geoportal.knowledge.application.prompts import JUDGE
from geoportal.knowledge.domain.model.fragments import SPECIES_KEY
from geoportal.knowledge.domain.verification import ReportFigures
from geoportal.knowledge.infrastructure.llm.ollama_adapters import (
    OllamaAnswerJudge,
    OllamaAnswerWriter,
    OllamaEmbeddings,
)
from geoportal.shared.infrastructure.configuration import Settings
from geoportal.shared.infrastructure.i18n import RequestTranslator
from geoportal.shared.infrastructure.ollama import Ollama

from .conftest import FIXTURES

pytestmark = pytest.mark.ollama

QUESTIONS = json.loads((FIXTURES / "chat_questions.json").read_text(encoding="utf-8"))


class _MemoryIndex:
    """The searches of `PgVectorIndex`, without a database."""

    def __init__(self, fragments, vectors):
        self._rows = list(zip(fragments, vectors, strict=True))

    def _hits(self, vector, rows):
        # Normalized vectors: the cosine is the product.
        hits = [Hit(f.position, f.kind, f.title, f"{f.title}\n{f.text}", f.image_index, f.metadata,
                    1 - sum(a * b for a, b in zip(v, vector, strict=True))) for f, v in rows]
        return sorted(hits, key=lambda h: h.distance)

    def search(self, flight_id, vector, k):
        return self._hits(vector, self._rows)[:k]

    def named(self, flight_id, vector, photos, files, *, species):
        return self._hits(vector, [(f, v) for f, v in self._rows
                                   if f.image_index in photos or f.metadata.get("file") in files
                                   or (species and f.metadata.get("key") == SPECIES_KEY)])


@pytest.fixture(scope="module")
def ollama():
    cfg = Settings()  # type: ignore[call-arg]
    client = Ollama(cfg.app_ollama_url, cfg.app_ollama_model, cfg.app_ollama_embedding_model, 60)
    if not client.reachable():
        pytest.skip("Ollama does not answer")
    return client


@pytest.fixture(scope="module")
def ask(ollama, fragments, report):
    cfg = Settings()  # type: ignore[call-arg]
    embeddings = OllamaEmbeddings(ollama, cfg.app_rag_dimension)
    figures = ReportFigures(90, {"huasai": 41, "ungurahui": 38, "aguaje": 11},
                            {p.index: p.palms for p in report.photos})
    chat = ReportChatService(
        embeddings, _MemoryIndex(fragments, embeddings.of_documents(fragments)),
        SimpleNamespace(figures=lambda _: figures), OllamaAnswerWriter(ollama),
        OllamaAnswerJudge(ollama),
        SimpleNamespace(history=lambda *_: [], record=lambda *_, **__: None), None,
        RequestTranslator, cfg.app_rag_retrieved_fragments, cfg.app_rag_max_distance)
    return lambda question, language: dict(
        chat.converse(1, report.flight_code, question, 1, language))["result"]


def _check(r, case):
    if case.get("absent"):
        # «or»: a true datum that does not answer the question, but is not invented either.
        assert (r["sourceType"] == "NO_CONTEXT" or not r["verified"]
                or case.get("or", "\0") in r["answer"]), r["answer"]
        return
    assert case.get("false", "\0") not in r["answer"], r["answer"]
    assert all(x.lower() in r["answer"].lower() for x in case["has"]), r["answer"]
    if not r["verified"]:
        pytest.xfail(f"right data, but as literal passages: {r['fallbackReason']}")


@pytest.mark.parametrize("case", QUESTIONS, ids=lambda c: c["q"])
def test_answers(ask, case):
    r = ask(case["q"], case.get("lang", "es"))
    print(f"{r['latencyMs']} ms | {r['fallbackReason']} | {r['answer']}")
    _check(r, case)


def test_the_judge(ollama, fragments):
    """A small model is not infallible: what matters is how many it gets right."""
    by_title = {f.title: f for f in fragments}
    judge = OllamaAnswerJudge(ollama)
    mistakes = {True: [], False: []}
    cases = json.loads((FIXTURES / "judge_cases.json").read_text(encoding="utf-8"))
    for case in cases:
        context = "\n\n".join(f"[F{i}] {title}\n{by_title[title].text}"
                              for i, title in enumerate(case["fragments"], 1))
        objection = judge.objection(JUDGE, f"FRAGMENTS:\n\n{context}\n\nQUESTION: {case['q']}\n\n"
                                           f"ANSWER: {case['answer']}")
        if (objection is None) is not case["right"]:
            mistakes[case["right"]].append(case["answer"])
    print("right ones rejected:", mistakes[True], "\nwrong ones accepted:", mistakes[False])
    assert len(mistakes[True]) <= 1 and len(mistakes[False]) <= 3
