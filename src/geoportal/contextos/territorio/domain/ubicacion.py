"""Ubicación administrativa (departamentos y provincias del Perú)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from geoportal.compartido.domain.vo import Extension


def enumerar(nombres: list[str]) -> str:
    """«A, B y C»; «y» pasa a «e» ante sonido /i/ (Ica, Iquitos, Hipólito…)."""
    if len(nombres) == 1:
        return nombres[0]
    ultimo = nombres[-1]
    minuscula = ultimo.lower()
    suena_i = ((minuscula.startswith("i") or minuscula.startswith("hi"))
               and not minuscula.startswith("hie") and not minuscula.startswith("hia"))
    return ", ".join(nombres[:-1]) + (" e " if suena_i else " y ") + ultimo


@dataclass(frozen=True)
class UbicacionAdministrativa:
    departamentos: list[str] = field(default_factory=list)
    provincias: list[str] = field(default_factory=list)

    @property
    def es_conocida(self) -> bool:
        return bool(self.departamentos)

    def describir(self) -> str:
        if not self.es_conocida:
            return ""
        deps = ("departamento de " if len(self.departamentos) == 1 else "departamentos de ") \
            + enumerar(self.departamentos)
        if not self.provincias:
            return "el " + deps
        provs = ("la provincia de " if len(self.provincias) == 1 else "las provincias de ") \
            + enumerar(self.provincias)
        return provs + ", " + deps


class DivisionPolitica(Protocol):
    def ubicar(self, extension: Extension) -> UbicacionAdministrativa: ...

    def nombres_conocidos(self) -> set[str]: ...

    def fuente(self) -> str: ...
