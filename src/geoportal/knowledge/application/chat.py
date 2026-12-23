"""Chat about a report: retrieve, write, check and only then answer."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

from geoportal.knowledge.application.command_services import REPORT_LANGUAGE
from geoportal.knowledge.application.outbound_services import (
    AnswerJudge,
    AnswerWriter,
    Conversations,
    Embeddings,
    Hit,
    ReportFacts,
    VectorIndex,
)
from geoportal.knowledge.application.prompts import ANSWER, JUDGE, LANGUAGE_NAMES
from geoportal.knowledge.domain.model.fragments import FragmentKind
from geoportal.knowledge.domain.verification import (
    ReportFigures,
    misattributed_figures,
    names_a_species,
    photos_asked,
)
from geoportal.shared.application.exceptions import ModelUnavailable
from geoportal.shared.application.i18n import Translator
from geoportal.shared.domain.figures import foreign_figures, numbers_in, vague_phrases

log = logging.getLogger(__name__)

# «[F2]», «[F1, F3]» or «[F1][F3]»: the F<n> label as a word is enough.
_REFERENCE = re.compile(r"(?<![A-Za-z0-9])F(\d{1,2})(?!\d)")
#: The model saying, in its own words, that the report does not cover the question.
_DENIAL = re.compile(r"^[^.\d]*(?:no est[áa] en el reporte|(?:is )?not in the report)[^.\d]*\.?$",
                     re.IGNORECASE)
_KIND_LABELS = {FragmentKind.FLIGHT: "Flight data", FragmentKind.PHOTOS: "Photos",
                FragmentKind.INVENTORY: "Inventory", FragmentKind.METHOD: "Detection method",
                FragmentKind.IMAGE: "Photo"}


def _label(i: int, hit: Hit) -> str:
    suffix = f", image {hit.image_index}" if hit.image_index is not None else ""
    return f"[F{i}] ({_KIND_LABELS.get(hit.kind, hit.kind)}: {hit.title}{suffix})"


def _shortened(text: str, length: int) -> str:
    return text if len(text) <= length else text[:length].rstrip() + "…"


def sources_resource(hits: list[Hit]) -> list[dict[str, Any]]:
    return [{
        "ref": f"F{i}",
        "kind": h.kind,
        "title": h.title,
        "imageIndex": h.image_index,
        "similarity": round(max(0.0, 1.0 - h.distance), 3),
        "excerpt": _shortened(h.text, 400),
        "lat": h.metadata.get("lat"),
        "lon": h.metadata.get("lon"),
    } for i, h in enumerate(hits, start=1)]


def allowed_figures(question: str, hits: list[Hit]) -> set[Decimal]:
    """The figures of the fragments. Those of the question do not count: the user may be wrong."""
    # …except the number of the photo they ask about, needed to say that it does not exist.
    allowed = {Decimal(i) for i in photos_asked(question).ids}
    for h in hits:
        allowed |= numbers_in(h.text, REPORT_LANGUAGE) | numbers_in(h.title, REPORT_LANGUAGE)
        if h.image_index is not None:
            allowed.add(Decimal(h.image_index))
    # Ordinals of an enumeration and zero.
    return allowed | {Decimal(i) for i in range(len(hits) + 1)}


def extractive_answer(hits: list[Hit], reason: str, t: Translator) -> str:
    """Always-correct fallback: the passages of the report, unwritten."""
    return "\n".join([t("chat.fallback.intro", reason=reason),
                      *(f"• [F{i}] {_shortened(h.text, 350)}" for i, h in enumerate(hits[:3], 1))])


def _point(hits: list[Hit], answer: str) -> list[dict[str, Any]]:
    """Coordinate to take the map to the cited image (read from the DATA, not from the text)."""
    for i in (int(n) for n in _REFERENCE.findall(answer)):
        if 1 <= i <= len(hits):
            h = hits[i - 1]
            if h.kind == FragmentKind.IMAGE and h.metadata.get("lat") is not None:
                return [{"lat": h.metadata["lat"], "lon": h.metadata["lon"],
                         "image_index": h.image_index}]
    return []


class ReportChatService:
    def __init__(self, embeddings: Embeddings, index: VectorIndex, facts: ReportFacts,
                 writer: AnswerWriter, judge: AnswerJudge, conversations: Conversations,
                 require_available: Callable[[int, int], dict],
                 translator_for: Callable[[str], Translator], k: int, max_distance: float) -> None:
        self._embeddings = embeddings
        self._index = index
        self._facts = facts
        self._writer = writer
        self._judge = judge
        self._conversations = conversations
        self._require_available = require_available
        self._translator_for = translator_for
        self._k = k
        self._max_distance = max_distance

    def prepare(self, project_id: int, flight_id: int, session_id: int | None) -> tuple[int, str]:
        status = self._require_available(project_id, flight_id)
        session = self._conversations.ensure_session(project_id, flight_id, session_id)
        return session, status["flightCode"]

    def converse(self, flight_id: int, flight_code: str, question: str, session_id: int,
                 language: str) -> Iterator[tuple[str, dict[str, Any]]]:
        t = self._translator_for(language)
        start = time.monotonic()
        question = question.strip()
        yield "session", {"sessionId": session_id, "flightCode": flight_code}

        history = self._conversations.history(session_id, 3)
        self._conversations.record(session_id, "user", question)
        figures = self._facts.figures(flight_id)
        try:
            hits = self._retrieve(flight_id, question, history, figures)
        except ModelUnavailable as exc:
            log.warning("No embeddings for the question: %s", exc)
            yield "error", {"message": t("chat.error.embeddings")}
            return
        yield "sources", {"sources": sources_resource(hits)}

        # The text is only delivered once checked: nothing unverified reaches the screen.
        text = self._write(flight_code, question, history, hits, language, t) if hits else ""
        if not hits or (text and _DENIAL.match(text)):
            reason = None
            if hits and misattributed_figures(question, figures):
                # They took a wrong figure for granted: the passage with the right one.
                hits = hits[:1]
                answer = f"{t('chat.wrong-figure')}\n• [F1] {hits[0].text}"
            else:
                answer, hits = t("chat.not-in-report"), []
        else:
            reason = self._objection(question, text, hits, figures, t)
            answer = extractive_answer(hits, reason, t) if reason else text
            if reason:
                log.info("Model answer discarded: %s", reason)

        sources = sources_resource(hits)
        source_type = "SEMANTIC" if hits else "NO_CONTEXT"
        latency = int((time.monotonic() - start) * 1000)
        self._conversations.record(session_id, "assistant", answer, source_type=source_type,
                                   latency_ms=latency, sources=sources)
        yield "result", {
            "answer": answer, "verified": reason is None, "fallbackReason": reason,
            "sourceType": source_type, "sources": sources,
            "data": [] if reason else _point(hits, text), "latencyMs": latency,
        }
        yield "done", {"latencyMs": latency}

    def _retrieve(self, flight_id: int, question: str, history: list[tuple[str, str]],
                  figures: ReportFigures) -> list[Hit]:
        """What the question names goes first; the rest, by similarity."""
        query = question
        if history and len(question) < 60:
            query = f"{history[-1][0]} {question}"
        vector = self._embeddings.of_query(query)
        photos = photos_asked(question)
        species = names_a_species(question, figures) or bool(misattributed_figures(question, figures))
        named = self._index.named(flight_id, vector, photos.ids, photos.files,
                                  species=species)[:self._k]
        ids = {h.id for h in named}
        similar = [h for h in self._index.search(flight_id, vector, self._k)
                   if h.distance <= self._max_distance and h.id not in ids]
        return (named + similar)[:self._k]

    def _write(self, flight_code: str, question: str, history: list[tuple[str, str]],
               hits: list[Hit], language: str, t: Translator) -> str | None:
        """`None` if the model does not answer."""
        previous = "".join(f"User: {q}\nAssistant: {a}\n" for q, a in history)
        user = (f"FRAGMENTS OF THE REPORT OF FLIGHT {flight_code}:\n\n{_context(hits)}\n\n"
                + (f"PREVIOUS CONVERSATION:\n{previous}\n" if previous else "")
                + f"QUESTION: {question}")
        system = ANSWER.format(not_in_report=t("chat.not-in-report"),
                               language=LANGUAGE_NAMES.get(language, "English"))
        try:
            return self._writer.write(system, user)
        except ModelUnavailable as exc:
            log.warning("The model did not answer; the extractive answer is delivered: %s", exc)
            return None

    def _objection(self, question: str, text: str | None, hits: list[Hit],
                   figures: ReportFigures, t: Translator) -> str | None:
        """Why the answer cannot be delivered, or `None`. The exact checks go before the judge."""
        if text is None:
            return t("chat.reason.model-unavailable")
        if not text:
            return t("chat.reason.empty")
        if foreign := foreign_figures(text, allowed_figures(question, hits)):
            return t("chat.reason.foreign-figures", figures=", ".join(foreign))
        if wrong := misattributed_figures(text, figures):
            return t("chat.reason.misattributed", figures=", ".join(wrong))
        if vague_phrases(text):
            return t("chat.reason.vague")
        try:
            objection = self._judge.objection(
                JUDGE, f"FRAGMENTS:\n\n{_context(hits)}\n\nQUESTION: {question}\n\nANSWER: {text}")
        except ModelUnavailable as exc:
            log.warning("The judge did not answer; the extractive answer is delivered: %s", exc)
            return t("chat.reason.model-unavailable")
        if objection is not None:
            log.info("The judge objects: %s", objection)
            return t("chat.reason.unsupported")
        return None


def _context(hits: list[Hit]) -> str:
    return "\n\n".join(f"{_label(i, h)}\n{h.text}" for i, h in enumerate(hits, 1))
