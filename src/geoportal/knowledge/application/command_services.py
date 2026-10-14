"""Commands of the semantic search: index a report and chat about its PDF.

CHAT
--------------------------------------------------------------------------
  1. The question becomes a vector and the fragments of the report OF THAT
     FLIGHT closest to it are retrieved (pgvector, cosine distance).
  2. If none is close enough, the answer is that the information is not in the
     report, without calling the model.
  3. The model writes ONLY with those fragments, citing them ([F1], [F2]…), and
     the answer arrives token by token.
  4. It is verified: every figure of the answer must be in the retrieved
     fragments. If not, the wording is discarded and the passages of the report
     are delivered as they are. The same if the model does not answer.

The chat only exists over a confirmed, extracted and indexed PDF: the rule is
enforced by the backend (409), not by the browser.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

from geoportal.knowledge.application.outbound_services import (
    AnswerWriter,
    Conversations,
    Embeddings,
    Hit,
    ReportSource,
    VectorIndex,
)
from geoportal.knowledge.domain.model.fragments import FragmentKind
from geoportal.knowledge.domain.services import Wording, build_fragments
from geoportal.shared.application.exceptions import ModelUnavailable
from geoportal.shared.application.i18n import Translator
from geoportal.shared.domain.figures import SPANISH, foreign_figures, numbers_in, vague_phrases

log = logging.getLogger(__name__)

_BATCH = 32

#: The reports are written in Spanish: so are their fragments.
REPORT_LANGUAGE = SPANISH


class ReportIndexer:
    def __init__(self, source: ReportSource, embeddings: Embeddings, index: VectorIndex,
                 wording: Wording) -> None:
        self._source = source
        self._embeddings = embeddings
        self._index = index
        self._wording = wording

    def __call__(self, report_id: int, flight_id: int, project_id: int) -> None:
        """It does not propagate: it runs in the background. If it fails, the
        report is left with the index FAILED and the chat explains why it is
        not available."""
        start = time.monotonic()
        try:
            self._source.mark_index(report_id, "INDEXING")
            fragments = build_fragments(self._source.load(report_id), self._wording)
            vectors: list[list[float]] = []
            for i in range(0, len(fragments), _BATCH):
                vectors += self._embeddings.of_documents(fragments[i:i + _BATCH])
            self._index.replace(report_id, flight_id, project_id, fragments, vectors)
            self._source.mark_index(report_id, "READY", fragments=len(fragments))
            log.info("Report %s indexed: %d fragments in %.1f s", report_id, len(fragments),
                     time.monotonic() - start)
        except Exception as exc:  # noqa: BLE001
            log.exception("Report %s could not be indexed", report_id)
            try:
                self._source.mark_index(report_id, "FAILED", f"{type(exc).__name__}: {exc}"[:1000])
            except Exception:  # noqa: BLE001
                log.exception("Besides, the indexing failure could not be recorded")


SYSTEM = """You are the assistant that answers questions about the PDF REPORT of a drone flight over aguajales (Mauritia flexuosa palm swamps) in the Peruvian Amazon. You answer ONLY with the information in the report FRAGMENTS you receive. The fragments are written in Spanish and come ordered from the most to the least relevant to the question: the answer is almost always in [F1] or [F2]; ignore the ones unrelated to the question.

ABSOLUTE RULES:
1. If the answer is not in the fragments, answer exactly: «{not_in_report}»
2. Copy the figures EXACTLY as they appear in the fragments, with their unit. Do not compute, add, average or round.
3. If a fragment says a value is UNREADABLE (ILEGIBLE), say it came corrupted in the report and could not be read. Never propose a value.
4. An image that FAILED (FALLO) has no measurements: do not say it has zero.
5. Do not use «approximately», «around», «about» or other vagueness.
6. At the end of each statement cite the fragment it comes from, like this: [F2].
7. Answer in {language}, in 1 to 4 sentences, without preambles or farewells."""

LANGUAGE_NAMES = {"en": "English", "es": "Spanish"}

# «[F2]», «[F1, F3]» or «[F1][F3]»: the F<n> label as a word is enough.
_REFERENCE = re.compile(r"(?<![A-Za-z0-9])F(\d{1,2})(?!\d)")
_KIND_LABELS = {FragmentKind.FLIGHT: "Flight data", FragmentKind.SUMMARY: "Summary",
                FragmentKind.IMAGE: "Table row", FragmentKind.FILES: "Generated files",
                FragmentKind.PAGE: "Page text"}


def _label(i: int, hit: Hit) -> str:
    where = []
    if hit.page:
        where.append(f"page {hit.page}")
    if hit.image_index is not None:
        where.append(f"image {hit.image_index}")
    suffix = f", {', '.join(where)}" if where else ""
    return f"[F{i}] ({_KIND_LABELS.get(hit.kind, hit.kind)}: {hit.title}{suffix})"


def sources_resource(hits: list[Hit]) -> list[dict[str, Any]]:
    return [{
        "ref": f"F{i}",
        "kind": h.kind,
        "title": h.title,
        "page": h.page,
        "imageIndex": h.image_index,
        "similarity": round(max(0.0, 1.0 - h.distance), 3),
        "excerpt": h.text if len(h.text) <= 400 else h.text[:400].rstrip() + "…",
        "lat": h.metadata.get("lat"),
        "lon": h.metadata.get("lon"),
    } for i, h in enumerate(hits, start=1)]


def allowed_figures(question: str, language: str, hits: list[Hit]) -> set[Decimal]:
    allowed = set(numbers_in(question, language))
    for h in hits:
        allowed |= numbers_in(h.text, REPORT_LANGUAGE)
        allowed |= numbers_in(h.title, REPORT_LANGUAGE)
        if h.page:
            allowed.add(Decimal(h.page))
        if h.image_index is not None:
            allowed.add(Decimal(h.image_index))
    # Ordinals of an enumeration and zero.
    allowed |= {Decimal(i) for i in range(len(hits) + 1)}
    return allowed


def extractive_answer(hits: list[Hit], reason: str, t: Translator) -> str:
    """Always-correct fallback: the passages of the report, unwritten."""
    lines = [t("chat.fallback.intro", reason=reason)]
    for i, h in enumerate(hits[:3], start=1):
        excerpt = h.text if len(h.text) <= 350 else h.text[:350].rstrip() + "…"
        lines.append(f"• [F{i}] {excerpt}")
    return "\n".join(lines)


def _point(hits: list[Hit], answer: str) -> list[dict[str, Any]]:
    """Coordinate to take the map to the cited image (read from the DATA, not from the text)."""
    # Only the images the answer CITES: flying to an image the model did not use
    # would take the map to a place unrelated to the answer.
    for i in (int(n) for n in _REFERENCE.findall(answer)):
        if 1 <= i <= len(hits):
            h = hits[i - 1]
            if h.kind == FragmentKind.IMAGE and h.metadata.get("lat") is not None:
                return [{"lat": h.metadata["lat"], "lon": h.metadata["lon"],
                         "image_index": h.image_index}]
    return []


class ReportChatService:
    def __init__(self, embeddings: Embeddings, index: VectorIndex, writer: AnswerWriter,
                 conversations: Conversations, require_available: Callable[[int, int], dict],
                 translator_for: Callable[[str], Translator], k: int, max_distance: float) -> None:
        self._embeddings = embeddings
        self._index = index
        self._writer = writer
        self._conversations = conversations
        self._require_available = require_available
        self._translator_for = translator_for
        self._k = k
        self._max_distance = max_distance

    def prepare(self, project_id: int, flight_id: int, session_id: int | None) -> tuple[int, str]:
        """Everything that can fail BEFORE opening the stream (404, 409): so the
        error arrives with the usual JSON contract and not as an SSE event."""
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

        # A short follow-up question («and image 20?») is searched together with
        # the previous one, which carries the topic.
        query = question
        if history and len(question) < 60:
            query = f"{history[-1][0]} {question}"
        try:
            vector = self._embeddings.of_query(query)
        except ModelUnavailable as exc:
            log.warning("No embeddings for the question: %s", exc)
            yield "error", {"message": t("chat.error.embeddings")}
            return

        hits = [h for h in self._index.search(flight_id, vector, self._k)
                if h.distance <= self._max_distance]
        sources = sources_resource(hits)
        yield "sources", {"sources": sources}

        if not hits:
            yield from self._close(session_id, start, t("chat.not-in-report"), True, None,
                                   "NO_CONTEXT", [], [])
            return

        context = "\n\n".join(f"{_label(i, h)}\n{h.text}" for i, h in enumerate(hits, 1))
        previous = "".join(f"User: {q}\nAssistant: {a}\n" for q, a in history)
        user = (f"FRAGMENTS OF THE REPORT OF FLIGHT {flight_code}:\n\n{context}\n\n"
                + (f"PREVIOUS CONVERSATION:\n{previous}\n" if previous else "")
                + f"QUESTION: {question}")
        system = SYSTEM.format(not_in_report=t("chat.not-in-report"),
                               language=LANGUAGE_NAMES.get(language, "English"))

        text = ""
        try:
            for piece in self._writer.stream(system, user):
                text += piece
                yield "token", {"text": piece}
        except ModelUnavailable as exc:
            log.warning("The model did not answer; the extractive answer is delivered: %s", exc)
            reason = t("chat.reason.model-unavailable")
            yield from self._close(session_id, start, extractive_answer(hits, reason, t), False,
                                   reason, "SEMANTIC", sources, _point(hits, ""))
            return

        text = text.strip()
        reason = None
        if not text:
            reason = t("chat.reason.empty")
        else:
            foreign = foreign_figures(text, allowed_figures(question, language, hits))
            if foreign:
                reason = t("chat.reason.foreign-figures", figures=", ".join(foreign))
            elif vague_phrases(text):
                reason = t("chat.reason.vague")
        if reason:
            log.info("Model answer discarded: %s", reason)
            yield from self._close(session_id, start, extractive_answer(hits, reason, t), False,
                                   reason, "SEMANTIC", sources, _point(hits, ""))
            return
        yield from self._close(session_id, start, text, True, None, "SEMANTIC", sources,
                               _point(hits, text))

    def _close(self, session_id: int, start: float, answer: str, verified: bool,
               reason: str | None, source_type: str, sources: list[dict[str, Any]],
               data: list[dict[str, Any]]) -> Iterator[tuple[str, dict[str, Any]]]:
        latency = int((time.monotonic() - start) * 1000)
        self._conversations.record(session_id, "assistant", answer, source_type=source_type,
                                   latency_ms=latency, sources=sources)
        yield "result", {
            "answer": answer, "verified": verified, "fallbackReason": reason,
            "sourceType": source_type, "sources": sources, "data": data, "latencyMs": latency,
        }
        yield "done", {"latencyMs": latency}
