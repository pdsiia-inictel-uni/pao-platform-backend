"""Puertos del contexto de reportes."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, BinaryIO, Protocol
from uuid import UUID

from geoportal.contextos.reportes.domain.modelo import RasterPublicado, VueloBasico


@dataclass(frozen=True)
class ReporteAlmacenado:
    ruta: Path
    sha256: str
    tamano_bytes: int


@dataclass(frozen=True)
class Previa:
    """PDF subido pero aún NO confirmado. Vive en un área de espera y caduca."""

    token: UUID
    proyecto_id: int
    ruta: Path
    nombre_original: str
    sha256: str
    tamano_bytes: int
    creada_en: datetime
    inspeccion: dict[str, Any]


class AlmacenDeReportes(Protocol):
    def guardar(self, proyecto_id: int, reporte_id: UUID, contenido: BinaryIO,
                limite_bytes: int) -> ReporteAlmacenado: ...

    def archivar(self, proyecto_id: int, reporte_id: UUID) -> Path | None:
        """Renombra con marca de tiempo. Los PDF originales nunca se borran al sustituir."""

    def eliminar(self, proyecto_id: int, reporte_id: UUID) -> None: ...

    def ruta_de(self, proyecto_id: int, reporte_id: UUID) -> Path | None: ...

    # --- vista previa -------------------------------------------------------------
    def guardar_previa(self, proyecto_id: int, contenido: BinaryIO, nombre_original: str,
                       limite_bytes: int) -> Previa: ...

    def anotar_previa(self, previa: Previa) -> None:
        """Persiste el resultado de la inspección junto al PDF en espera."""

    def previa(self, proyecto_id: int, token: UUID) -> Previa | None: ...

    def promover_previa(self, previa: Previa, reporte_id: UUID) -> ReporteAlmacenado:
        """Mueve el PDF en espera a su sitio definitivo."""

    def descartar_previa(self, proyecto_id: int, token: UUID) -> bool: ...

    def purgar_previas(self, mas_antiguas_que_minutos: int) -> int: ...

    def eliminar_del_proyecto(self, proyecto_id: int) -> int:
        """Borra TODOS los PDF del proyecto (vigentes, sustituidos y en espera).
        Devuelve cuántos PDF se borraron."""


@dataclass(frozen=True)
class Inspeccion:
    """Lo que el PDF dice de sí mismo, leído sin persistir nada."""

    ok: bool
    error_code: str | None = None
    error_message: str | None = None
    flight_code: str | None = None
    zone: str | None = None
    version: str | None = None
    capture_date: date | None = None
    source_folder: str | None = None
    template_version: str | None = None
    generated_at: datetime | None = None
    page_count: int = 0
    image_count: int = 0
    images_ok: int = 0
    images_failed: int = 0
    images_pending: int = 0
    facts: list[dict[str, Any]] = field(default_factory=list)
    assets: dict[str, str] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)


class ExtractorDeReportes(Protocol):
    """Lectura del PDF y persistencia de lo extraído (esquema `rag`)."""

    def inspeccionar(self, ruta: Path) -> Inspeccion: ...

    def registrar_pendiente(self, *, external_id: UUID, flight_id: int, project_id: int,
                            ruta: Path, filename: str) -> int:
        """Reserva la fila en PENDING (sustituyendo la anterior del vuelo)."""

    def procesar(self, report_id: int, flight_id: int, project_id: int, ruta: Path) -> bool:
        """Extrae y persiste. No propaga: si falla, deja el reporte en FAILED.
        Devuelve `True` si el reporte quedó READY."""

    def eliminar_reporte(self, flight_id: int) -> tuple[UUID, str] | None:
        """Borra el reporte del vuelo (cascada: hechos, filas, fragmentos)."""

    def estado(self, flight_id: int) -> dict[str, Any] | None: ...

    def reporte_listo(self, flight_id: int) -> dict[str, Any] | None:
        """id interno, external_id, ruta y estado del índice del reporte READY, o None."""

    def vuelos(self, project_id: int) -> list[dict[str, Any]]: ...

    def geojson(self, flight_id: int) -> dict[str, Any]: ...

    def hechos(self, flight_id: int) -> list[dict[str, Any]]: ...

    def assets(self, flight_id: int) -> dict[str, str]: ...

    def recuadro(self, flight_id: int) -> dict[str, float] | None: ...


class VuelosDelProyecto(Protocol):
    def por_id(self, proyecto_id: int, vuelo_id: int) -> VueloBasico | None: ...

    def por_codigo(self, proyecto_id: int, codigo: str) -> VueloBasico | None: ...

    def encontrar_o_crear(self, proyecto_id: int, codigo: str, zona: str | None,
                          version: str | None, fecha_captura: date | None,
                          carpeta_origen: str | None) -> tuple[VueloBasico, bool]: ...

    def cuantos(self, proyecto_id: int) -> int: ...

    def unico(self, proyecto_id: int) -> VueloBasico | None: ...


@dataclass(frozen=True)
class OrtofotoDelProyecto:
    slug: str
    titulo: str
    wms_layer: str
    srid_nativo: int
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
    gsd_cm: Decimal | None
    vuelo_id: int | None
    codigo_vuelo: str | None
    fecha_captura: date | None
    tipo_producto: str
    tipo_dato: str | None
    bandas: int


@dataclass(frozen=True)
class EnvolventeDelProyecto:
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
    centro_lon: float
    centro_lat: float
    superficie_ha: float


class RastersDelProyecto(Protocol):
    def rasters_de(self, vuelo_id: int) -> list[RasterPublicado]: ...

    def ortofotos_del_proyecto(self, proyecto_id: int) -> list[OrtofotoDelProyecto]: ...

    def asociar(self, slug: str, vuelo_id: int, proyecto_id: int) -> bool: ...

    def envolvente_del_proyecto(self, proyecto_id: int) -> EnvolventeDelProyecto | None: ...


@dataclass(frozen=True)
class Redaccion:
    texto: str
    del_modelo: bool
    verificada: bool
    motivo: str | None


class RedaccionDeResumen(Protocol):
    def redactar(self, hechos: dict[str, Any], referencia: str) -> Redaccion: ...


class TareasEnSegundoPlano(Protocol):
    def lanzar(self, funcion, *argumentos) -> None:
        """Ejecuta sin bloquear la respuesta (la subida responde 201/202 de inmediato)."""


class AlTerminarExtraccion(Protocol):
    def __call__(self, report_id: int, flight_id: int, project_id: int) -> None:
        """Lo que sigue a una extracción READY: la indexación semántica."""
