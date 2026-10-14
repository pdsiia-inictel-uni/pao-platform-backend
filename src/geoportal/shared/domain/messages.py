"""A message for the user, not yet written in any language.

Warnings, notes and findings travel through the domain and the application as
`Message` (a code and its parameters). The interfaces layer writes them in the
language of the request. A parameter can itself be a `Message` (for instance,
the name of a product type inside a sentence).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Message:
    code: str
    params: Mapping[str, Any] = field(default_factory=dict)

    @staticmethod
    def of(code: str, **params: Any) -> Message:
        return Message(code, params)

    def as_dict(self) -> dict[str, Any]:
        """Storable form (JSON column)."""
        return {"code": self.code, "params": {
            k: v.as_dict() if isinstance(v, Message) else v for k, v in self.params.items()}}

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> Message:
        params = {k: Message.from_dict(v) if isinstance(v, Mapping) and "code" in v else v
                  for k, v in (data.get("params") or {}).items()}
        return Message(str(data["code"]), params)
