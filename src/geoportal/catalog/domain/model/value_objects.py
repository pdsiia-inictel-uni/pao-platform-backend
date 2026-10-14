"""Value Objects of the curated catalog."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from geoportal.shared.domain.exceptions import InvalidDomainValue


@dataclass(frozen=True)
class Hectares:
    value: Decimal

    def __post_init__(self) -> None:
        if self.value < 0:
            raise InvalidDomainValue("area.negative", value=self.value)
        object.__setattr__(self, "value", Decimal(self.value).quantize(Decimal("0.0001"),
                                                                       rounding=ROUND_HALF_UP))

    def plus(self, other: Hectares) -> Hectares:
        return Hectares(self.value + other.value)


ZERO_HECTARES = Hectares(Decimal(0))
