"""Source of the political division of Peru."""

from __future__ import annotations

from typing import Protocol

from geoportal.shared.domain.messages import Message
from geoportal.shared.domain.value_objects import Extent
from geoportal.territory.domain.model.value_objects import AdministrativeLocation


class PoliticalDivision(Protocol):
    def locate(self, extent: Extent) -> AdministrativeLocation: ...

    def known_names(self) -> set[str]: ...

    def attribution(self) -> Message: ...
