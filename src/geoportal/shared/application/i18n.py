"""Port to write text in the caller's language."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Protocol


class Translator(Protocol):
    @property
    def language(self) -> str:
        """`en` or `es`: the language of the current request."""

    def __call__(self, code: str, **params: Any) -> str:
        """The message `code` in the current language, with its parameters filled in."""

    def number(self, value: Decimal | int | float) -> str:
        """A figure written as the current language writes it."""

    def join(self, items: list[str]) -> str:
        """«A, B and C» / «A, B y C»."""
