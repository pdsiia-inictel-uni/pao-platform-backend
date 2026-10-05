"""Casos de uso de proyectos."""

from __future__ import annotations

from typing import Any

from geoportal.contextos.proyectos.domain.modelo import (
    Proyecto,
    ProyectoConResumen,
    ProyectoNoEncontrado,
    ProyectoRepositorio,
    slug_de,
)

_MAXIMO_INTENTOS = 100


def proyecto_dto(p: Proyecto, vuelos: int = 0, con_reporte: int = 0, ortofotos: int = 0
                 ) -> dict[str, Any]:
    return {"id": p.id, "slug": p.slug, "nombre": p.nombre, "descripcion": p.descripcion,
            "creadoEn": p.creado_en, "vuelos": vuelos, "conReporte": con_reporte,
            "ortofotos": ortofotos}


def resumen_dto(r: ProyectoConResumen) -> dict[str, Any]:
    return proyecto_dto(r.proyecto, r.vuelos, r.con_reporte, r.ortofotos)


class ListarProyectos:
    def __init__(self, repositorio: ProyectoRepositorio) -> None:
        self._repositorio = repositorio

    def ejecutar(self) -> list[dict[str, Any]]:
        return [resumen_dto(r) for r in self._repositorio.listar()]


class CrearProyecto:
    """Si el slug ya existe se numera («-2», «-3»…) en vez de rechazar: dos
    campañas pueden llamarse igual con toda legitimidad."""

    def __init__(self, repositorio: ProyectoRepositorio) -> None:
        self._repositorio = repositorio

    def ejecutar(self, nombre: str | None, descripcion: str | None) -> Proyecto:
        proyecto = Proyecto.nuevo(nombre, descripcion)
        base = slug_de(proyecto.nombre)
        slug, n = base, 2
        while self._repositorio.existe_slug(slug) and n <= _MAXIMO_INTENTOS:
            slug, n = f"{base}-{n}", n + 1
        if self._repositorio.existe_slug(slug):
            raise RuntimeError(f"no se pudo derivar un identificador libre para «{nombre}»")
        return self._repositorio.guardar(proyecto, slug)


class ExigirProyecto:
    """Frontera de aislamiento: toda ruta bajo un proyecto empieza aquí."""

    def __init__(self, repositorio: ProyectoRepositorio) -> None:
        self._repositorio = repositorio

    def ejecutar(self, proyecto_id: int) -> Proyecto:
        proyecto = self._repositorio.buscar_por_id(proyecto_id)
        if proyecto is None:
            raise ProyectoNoEncontrado(proyecto_id)
        return proyecto
