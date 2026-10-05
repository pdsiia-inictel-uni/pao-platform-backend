"""División política del Perú desde GeoJSON empaquetado (geoBoundaries).

Sin salir a internet: los límites viajan con la aplicación. Se cargan una vez,
de forma perezosa, en un índice espacial STRtree.
"""

from __future__ import annotations

import gzip
import json
import logging
import threading
import time
from pathlib import Path

from shapely import STRtree
from shapely.geometry import box, shape
from shapely.geometry.base import BaseGeometry

from geoportal.compartido.domain.vo import Extension
from geoportal.contextos.territorio.domain.ubicacion import UbicacionAdministrativa

log = logging.getLogger(__name__)

_DATOS = Path(__file__).parent / "datos"
DEPARTAMENTOS = _DATOS / "peru-departamentos.geojson.gz"
PROVINCIAS = _DATOS / "peru-provincias.geojson.gz"
FUENTE = ("Límites: geoBoundaries — departamentos de Wikimedia Commons (dominio público) y "
          "provincias del IGN Perú y OCHA ROLAC (CC BY 3.0 IGO).")
_MAXIMO_POR_NIVEL = 3
_LADO_MINIMO = 1e-5
_NOMBRES_DE_USO = {"Municipalidad Metropolitana de Lima": "Lima", "El Callao": "Callao"}


class _Nivel:
    def __init__(self, nombres: list[str], geometrias: list[BaseGeometry]) -> None:
        self.nombres = nombres
        self.geometrias = geometrias
        self.arbol = STRtree(geometrias)


class DivisionPoliticaGeoJson:
    def __init__(self) -> None:
        self._niveles: tuple[_Nivel, _Nivel, set[str]] | None = None
        self._cerrojo = threading.Lock()

    def _cargar(self) -> tuple[_Nivel, _Nivel, set[str]]:
        if self._niveles is None:
            with self._cerrojo:
                if self._niveles is None:
                    inicio = time.monotonic()
                    nombres: set[str] = set()
                    deps = self._indexar(DEPARTAMENTOS, nombres)
                    provs = self._indexar(PROVINCIAS, nombres)
                    self._niveles = (deps, provs, nombres)
                    log.info("División política cargada: %d unidades en %d ms", len(nombres),
                             (time.monotonic() - inicio) * 1000)
        return self._niveles

    @staticmethod
    def _indexar(ruta: Path, conocidos: set[str]) -> _Nivel:
        with gzip.open(ruta, "rt", encoding="utf-8") as f:
            datos = json.load(f)
        nombres, geometrias = [], []
        for rasgo in datos.get("features", []):
            nombre = (rasgo.get("properties", {}).get("shapeName") or "").strip()
            nombre = _NOMBRES_DE_USO.get(nombre, nombre)
            try:
                geometria = shape(rasgo.get("geometry"))
            except Exception:  # noqa: BLE001 — una unidad ilegible no tumba las demás
                continue
            if not nombre or geometria.is_empty:
                continue
            if not geometria.is_valid:
                geometria = geometria.buffer(0)
            nombres.append(nombre)
            geometrias.append(geometria)
            conocidos.add(nombre)
        return _Nivel(nombres, geometrias)

    def ubicar(self, extension: Extension) -> UbicacionAdministrativa:
        deps, provs, _ = self._cargar()
        recuadro = _recuadro(extension)
        return UbicacionAdministrativa(_cubren(deps, recuadro), _cubren(provs, recuadro))

    def nombres_conocidos(self) -> set[str]:
        return self._cargar()[2]

    def fuente(self) -> str:
        return FUENTE


def _recuadro(e: Extension) -> BaseGeometry:
    min_x, max_x, min_y, max_y = e.min_x, e.max_x, e.min_y, e.max_y
    if max_x - min_x < _LADO_MINIMO:
        c = (min_x + max_x) / 2
        min_x, max_x = c - _LADO_MINIMO / 2, c + _LADO_MINIMO / 2
    if max_y - min_y < _LADO_MINIMO:
        c = (min_y + max_y) / 2
        min_y, max_y = c - _LADO_MINIMO / 2, c + _LADO_MINIMO / 2
    return box(min_x, min_y, max_x, max_y)


def _cubren(nivel: _Nivel, recuadro: BaseGeometry) -> list[str]:
    """Las unidades que solapan el recuadro, de mayor a menor solape (máximo 3)."""
    solapes: dict[str, float] = {}
    for i in nivel.arbol.query(recuadro):
        geometria = nivel.geometrias[i]
        try:
            if not geometria.intersects(recuadro):
                continue
            area = geometria.intersection(recuadro).area
        except Exception:  # noqa: BLE001 — geometría problemática: se usa su envolvente
            area = geometria.envelope.intersection(recuadro).area
        solapes[nivel.nombres[i]] = solapes.get(nivel.nombres[i], 0.0) + area
    ordenados = sorted(solapes.items(), key=lambda kv: (-kv[1], kv[0]))
    return [nombre for nombre, _ in ordenados[:_MAXIMO_POR_NIVEL]]
