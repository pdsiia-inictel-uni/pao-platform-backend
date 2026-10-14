"""Internationalization: message catalogs and the language of the current request.

The catalogs follow the layout of a Spring `MessageSource`: `messages.properties`
holds the default language (English) and `messages_es.properties` the Spanish
translation. A message without translation falls back to English, and an unknown
code to the code itself, so a missing entry is visible but never breaks a
response.

The language comes from the `Accept-Language` header (see `LanguageMiddleware`)
and is kept in a context variable, so it reaches the worker threads that serve
each request without being passed around by hand.
"""

from __future__ import annotations

import logging
import re
from contextvars import ContextVar
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from geoportal.shared.domain.figures import format_number

log = logging.getLogger(__name__)

ENGLISH, SPANISH = "en", "es"
SUPPORTED_LANGUAGES = (ENGLISH, SPANISH)
DEFAULT_LANGUAGE = ENGLISH

_DIRECTORY = Path(__file__).parent
_UNICODE_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_current: ContextVar[str] = ContextVar("language", default=DEFAULT_LANGUAGE)


def resolve_language(accept_language: str | None) -> str:
    """The supported language the client prefers most (`es-PE,es;q=0.9,en;q=0.8` → `es`)."""
    if not accept_language:
        return DEFAULT_LANGUAGE
    candidates: list[tuple[float, int, str]] = []
    for position, part in enumerate(accept_language.split(",")):
        tag, _, parameters = part.strip().partition(";")
        weight = 1.0
        if parameters.strip().startswith("q="):
            try:
                weight = float(parameters.strip()[2:])
            except ValueError:
                weight = 0.0
        primary = tag.strip().lower().split("-")[0]
        if primary in SUPPORTED_LANGUAGES and weight > 0:
            candidates.append((-weight, position, primary))
    return min(candidates)[2] if candidates else DEFAULT_LANGUAGE


def current_language() -> str:
    return _current.get()


def use_language(language: str):
    """Sets the language of the current context; returns the token to restore it."""
    return _current.set(language if language in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE)


def restore_language(token) -> None:
    _current.reset(token)


@lru_cache(maxsize=len(SUPPORTED_LANGUAGES))
def _catalog(language: str) -> dict[str, str]:
    name = "messages.properties" if language == DEFAULT_LANGUAGE else f"messages_{language}.properties"
    entries: dict[str, str] = {}
    for line in (_DIRECTORY / name).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        # As in Java .properties, ` ` keeps a significant leading or trailing space.
        entries[key.strip()] = _UNICODE_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), value.strip())
    return entries


def translate(code: str, language: str | None = None, **params: Any) -> str:
    language = language or current_language()
    template = _catalog(language).get(code) or _catalog(DEFAULT_LANGUAGE).get(code)
    if template is None:
        log.warning("Message without translation: %s", code)
        return code
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError):
        log.warning("Message %s could not be filled with %s", code, params)
        return template


def join_items(items: list[str], language: str | None = None) -> str:
    """«A, B and C» in English; «A, B y C» in Spanish, where «y» becomes «e»
    before an /i/ sound (Ica, Iquitos, Hipólito…)."""
    language = language or current_language()
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    last = items[-1]
    if language == SPANISH:
        lower = last.lower()
        sounds_i = ((lower.startswith("i") or lower.startswith("hi"))
                    and not lower.startswith("hie") and not lower.startswith("hia"))
        conjunction = " e " if sounds_i else " y "
    else:
        conjunction = " and "
    return ", ".join(items[:-1]) + conjunction + last


class RequestTranslator:
    """Implements the application `Translator` port with the language of the request."""

    def __init__(self, language: str | None = None) -> None:
        self._fixed = language

    @property
    def language(self) -> str:
        return self._fixed or current_language()

    def __call__(self, code: str, **params: Any) -> str:
        return translate(code, self.language, **params)

    def number(self, value: Decimal | int | float) -> str:
        return format_number(value, self.language)

    def join(self, items: list[str]) -> str:
        return join_items(items, self.language)
