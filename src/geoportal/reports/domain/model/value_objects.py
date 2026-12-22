"""Value Objects of the reports context."""

from __future__ import annotations

from dataclasses import dataclass

FLIGHT_CODE_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,62}[a-z0-9]$"

#: Species of the palm inventory (key → name). Adding one also needs its `fact.palms_<key>` messages.
PALM_SPECIES = {"huasai": "Huasaí", "ungurahui": "Ungurahui", "aguaje": "Aguaje"}


@dataclass(frozen=True)
class FlightReference:
    id: int
    code: str
