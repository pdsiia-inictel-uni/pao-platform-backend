"""Prose writing of the project summary with the local model.

The model computes and adds nothing: it rewrites a correct reference. What it
writes is verified (figures and vagueness) and, if it does not pass, the
reference is delivered.
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any

from geoportal.reports.application.outbound_services import Narrative
from geoportal.shared.application.exceptions import ModelUnavailable
from geoportal.shared.domain.figures import foreign_figures, numbers_in, vague_phrases
from geoportal.shared.domain.messages import Message
from geoportal.shared.infrastructure.ollama import Ollama

log = logging.getLogger(__name__)

LANGUAGE_NAMES = {"en": "English", "es": "Peruvian Spanish"}

SYSTEM = """You are the assistant of a geoportal of aguajales (Mauritia flexuosa palm swamps) in the Peruvian Amazon.

You receive verified FACTS about a project and a correct REFERENCE TEXT. Your ONLY task is to rewrite the reference as a short paragraph (2 to 4 sentences), clear and professional.

ABSOLUTE RULES:
1. Use ONLY the facts. Do NOT add places, rivers, districts, dates, figures, species, institutions, causes or recommendations that are not in the facts.
2. Copy the figures EXACTLY as they appear, with their unit. Do not round or convert units.
3. Do NOT use «approximately», «around», «about» or any other vagueness.
4. If the facts say the chat is not available, say so and say what is missing to enable it, as the chat state says.
5. No preambles, no titles, no lists and no farewells. Return only the paragraph.

Write in {language}, with a professional and direct tone."""

MAX_CHARACTERS = 1200


def _clean(text: str) -> str:
    text = (text or "").strip()
    for opening, closing in (('"', '"'), ("«", "»"), ("“", "”")):
        if len(text) > 1 and text.startswith(opening) and text.endswith(closing):
            text = text[1:-1].strip()
    return text


def verify(text: str, facts: dict[str, Any], reference: str, language: str) -> Message | None:
    if not text:
        return Message.of("narrative.reason.empty")
    if len(text) > MAX_CHARACTERS:
        return Message.of("narrative.reason.too-long")
    # The reference and the facts are written in the language of the request.
    source = reference + "\n" + json.dumps(facts, ensure_ascii=False)
    allowed = numbers_in(source, language)
    allowed.add(Decimal(0))
    foreign = foreign_figures(text, allowed)
    if foreign:
        return Message.of("narrative.reason.foreign-figures", figures=", ".join(foreign))
    if vague_phrases(text):
        return Message.of("narrative.reason.vague")
    return None


class OllamaSummaryWriter:
    """Implements `SummaryWriter`."""

    def __init__(self, ollama: Ollama) -> None:
        self._ollama = ollama

    def write(self, facts: dict[str, Any], reference: str, language: str) -> Narrative:
        context = (f"FACTS (json):\n{json.dumps(facts, ensure_ascii=False, indent=1)}\n\n"
                   "REFERENCE TEXT (correct but dry; rewrite it with better prose without "
                   f"changing a single figure or adding anything):\n{reference}")
        system = SYSTEM.format(language=LANGUAGE_NAMES.get(language, "English"))
        try:
            text = _clean(self._ollama.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": context}],
                temperature=0.2, max_tokens=350, timeout=120))
        except ModelUnavailable as exc:
            log.warning("The summary could not be written with the model: %s", exc)
            return Narrative(reference, False, True, Message.of("narrative.reason.model-unavailable"))
        reason = verify(text, facts, reference, language)
        if reason:
            log.info("Model summary discarded: %s %s", reason.code, dict(reason.params))
            return Narrative(reference, False, True, reason)
        return Narrative(text, True, True, None)
