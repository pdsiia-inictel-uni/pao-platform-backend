"""Proyecto: la carpeta de trabajo del usuario.

Agrupa todo lo de una zona —vuelos, reportes y capas—. Es la única unidad que
el usuario nombra y elige; el vuelo queda por debajo y se deduce del propio PDF.
Cada proyecto es independiente: ninguna consulta cruza la frontera de otro.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from geoportal.compartido.domain.excepciones import DatoDeDominioInvalido, RecursoNoEncontrado

NOMBRE_MAXIMO = 120
DESCRIPCION_MAXIMA = 2000


class ProyectoNoEncontrado(RecursoNoEncontrado):
    def __init__(self, proyecto_id: int) -> None:
        super().__init__(f"No existe el proyecto {proyecto_id}.")


@dataclass(frozen=True)
class Proyecto:
    id: int | None
    slug: str | None
    nombre: str
    descripcion: str | None
    creado_en: datetime | None

    @staticmethod
    def nuevo(nombre: str | None, descripcion: str | None) -> Proyecto:
        if nombre is None or not nombre.strip():
            raise DatoDeDominioInvalido("El proyecto necesita un nombre.")
        nombre = nombre.strip()
        if len(nombre) > NOMBRE_MAXIMO:
            raise DatoDeDominioInvalido(
                f"El nombre del proyecto no puede superar los {NOMBRE_MAXIMO} caracteres.")
        if descripcion is not None:
            descripcion = descripcion.strip() or None
            if descripcion and len(descripcion) > DESCRIPCION_MAXIMA:
                raise DatoDeDominioInvalido(
                    f"La descripción no puede superar los {DESCRIPCION_MAXIMA} caracteres.")
        return Proyecto(None, None, nombre, descripcion, None)


def slug_de(nombre: str) -> str:
    """«Aguajales de Parinari 2025» → «aguajales-de-parinari-2025».

    El usuario no escribe dos campos para lo mismo: el slug se deriva del nombre
    con la misma regla que sostiene la base de datos. Si no queda nada
    utilizable, se usa un prefijo genérico en vez de fallar.
    """
    sin_marcas = "".join(c for c in unicodedata.normalize("NFD", nombre)
                         if unicodedata.category(c) != "Mn")
    base = re.sub(r"[^a-z0-9]+", "-", sin_marcas.lower()).strip("-")
    if len(base) < 3:
        base = "proyecto-" + base
    base = base.strip("-") if len(base) <= 60 else base[:60].rstrip("-")
    return base


@dataclass(frozen=True)
class ProyectoConResumen:
    proyecto: Proyecto
    vuelos: int
    con_reporte: int
    ortofotos: int


class ProyectoRepositorio(Protocol):
    def listar(self) -> list[ProyectoConResumen]: ...

    def buscar_por_id(self, proyecto_id: int) -> Proyecto | None: ...

    def existe_slug(self, slug: str) -> bool: ...

    def guardar(self, proyecto: Proyecto, slug: str) -> Proyecto: ...

    def eliminar(self, proyecto_id: int) -> bool: ...

    def contenido(self, proyecto_id: int) -> dict[str, int]:
        """Cuántos vuelos, reportes, fragmentos y mensajes tiene (para informar del borrado)."""
