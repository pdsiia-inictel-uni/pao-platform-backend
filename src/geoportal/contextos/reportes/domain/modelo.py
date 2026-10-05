"""Reporte de un vuelo: excepciones, firma del PDF y cotejo con las ortofotos."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from geoportal.compartido.domain.excepciones import (
    Conflicto,
    PeticionInvalida,
    RecursoNoEncontrado,
)
from geoportal.compartido.domain.vo import Extension

PATRON_CODIGO_VUELO = r"^[a-z0-9][a-z0-9._-]{0,62}[a-z0-9]$"


class ReporteRechazado(PeticionInvalida):
    """El PDF no se acepta (no es PDF, vacío, demasiado grande, plantilla
    desconocida). El mensaje es útil para quien sube el archivo: se entrega tal cual."""


class VueloNoEncontrado(RecursoNoEncontrado):
    """404 y nunca 403, aunque la causa sea que el vuelo es de otro proyecto: un
    403 confirmaría que existe y permitiría enumerar vuelos ajenos."""


class PreviaNoEncontrada(RecursoNoEncontrado):
    def __init__(self) -> None:
        super().__init__("La vista previa no existe o ya caducó. Vuelva a seleccionar el PDF.")


class ChatNoDisponible(Conflicto):
    """El vuelo existe pero su reporte no está listo para conversar. El mensaje dice qué falta."""


MAGICO_PDF = b"%PDF-"


def es_pdf(cabecera: bytes) -> bool:
    return cabecera[:len(MAGICO_PDF)] == MAGICO_PDF


@dataclass(frozen=True)
class VueloBasico:
    id: int
    codigo: str
    fecha_captura: date | None


class EstadoReporte(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    READY = "READY"
    FAILED = "FAILED"


class EstadoIndice(str, Enum):
    PENDING = "PENDING"
    INDEXING = "INDEXING"
    READY = "READY"
    FAILED = "FAILED"


def motivo_chat_no_disponible(estado: str | None, indice: str | None) -> str | None:
    """`None` si se puede conversar; si no, el motivo en palabras del usuario.

    El chat es SOLO sobre el PDF confirmado: exige el reporte extraído (READY) y
    sus fragmentos indexados para la búsqueda semántica (índice READY).
    """
    if estado is None:
        return ("Este vuelo no tiene reporte: el chat se activa cuando se sube, se revisa en la "
                "vista previa y se confirma su reporte PDF.")
    if estado == EstadoReporte.FAILED:
        return ("El reporte de este vuelo no se pudo procesar, así que no hay nada sobre lo que "
                "conversar. Suba de nuevo el PDF del reporte de resultados.")
    if estado != EstadoReporte.READY or indice in (None, EstadoIndice.PENDING, EstadoIndice.INDEXING):
        return ("El reporte de este vuelo todavía se está procesando e indexando; el chat se "
                "activará en cuanto termine.")
    if indice == EstadoIndice.FAILED:
        return ("El reporte se extrajo, pero no se pudo indexar para la búsqueda semántica "
                "(el modelo de embeddings no respondió). Vuelva a confirmar el PDF cuando el "
                "modelo esté disponible.")
    return None


# ---------------------------------------------------------------------------
#  Coherencia entre el reporte y las ortofotos del vuelo
# ---------------------------------------------------------------------------
class Gravedad(str, Enum):
    CORRECTO = "CORRECTO"
    AVISO = "AVISO"
    GRAVE = "GRAVE"


@dataclass(frozen=True)
class Hallazgo:
    codigo: str
    gravedad: Gravedad
    mensaje: str


@dataclass(frozen=True)
class RasterPublicado:
    slug: str
    titulo: str
    extension: Extension


_PUBLICABLES = ("raster_cobertura", "kmz")


def _sin_extension(nombre: str | None) -> str:
    if not nombre:
        return ""
    punto = nombre.rfind(".")
    return nombre[:punto] if punto > 0 else nombre


def cotejar(declarados: dict[str, str], publicados: list[RasterPublicado],
            recuadro: Extension | None) -> list[Hallazgo]:
    """Compara lo que DECLARA el reporte con lo que hay PUBLICADO.

    Los nombres pueden engañar (un renombrado); la geometría no: si la ortofoto
    no solapa los puntos del reporte, es de otro vuelo.
    """
    if not declarados:
        return [Hallazgo("SIN_REPORTE", Gravedad.AVISO,
                         "Este vuelo no tiene un reporte procesado, así que no hay nada con lo que "
                         "contrastar la ortofoto.")]
    if not publicados:
        return [Hallazgo("SIN_ORTOFOTO", Gravedad.AVISO,
                         f"El reporte declara «{declarados.get('kmz', 'un archivo KMZ')}» pero este "
                         "vuelo no tiene ninguna ortofoto publicada. Súbala y asóciela al vuelo para "
                         "verla bajo los puntos.")]
    hallazgos: list[Hallazgo] = []
    bases = [_sin_extension(v) for k, v in declarados.items() if k in _PUBLICABLES]
    for raster in publicados:
        base = _sin_extension(raster.titulo)
        if not any(d.lower() == base.lower() for d in bases):
            hallazgos.append(Hallazgo(
                "NOMBRE_NO_DECLARADO", Gravedad.AVISO,
                f"La ortofoto publicada se llama «{raster.titulo}» y el reporte no declara ningún "
                f"archivo con ese nombre. Declara: {', '.join(bases)}. Puede ser un renombrado, o "
                "el archivo de otro vuelo."))
    if recuadro is not None:
        for raster in publicados:
            e = raster.extension
            solapan = (e.min_x <= recuadro.max_x and e.max_x >= recuadro.min_x
                       and e.min_y <= recuadro.max_y and e.max_y >= recuadro.min_y)
            if not solapan:
                hallazgos.append(Hallazgo(
                    "FUERA_DE_ZONA", Gravedad.GRAVE,
                    f"La ortofoto «{raster.titulo}» cubre una zona que NO se solapa con las imágenes "
                    "de este reporte. Casi con seguridad pertenece a otro vuelo. La ortofoto va de "
                    f"({e.min_x:.4f}, {e.min_y:.4f}) a ({e.max_x:.4f}, {e.max_y:.4f}) y las imágenes "
                    f"del reporte, de ({recuadro.min_x:.4f}, {recuadro.min_y:.4f}) a "
                    f"({recuadro.max_x:.4f}, {recuadro.max_y:.4f})."))
                continue
            t = 0.0001
            contiene = (e.min_x - t <= recuadro.min_x and e.max_x + t >= recuadro.max_x
                        and e.min_y - t <= recuadro.min_y and e.max_y + t >= recuadro.max_y)
            if not contiene:
                hallazgos.append(Hallazgo(
                    "COBERTURA_PARCIAL", Gravedad.AVISO,
                    f"La ortofoto «{raster.titulo}» no llega a cubrir todas las imágenes del "
                    "reporte: parte de los puntos quedan fuera de ella."))
    if not hallazgos:
        hallazgos.append(Hallazgo("COHERENTE", Gravedad.CORRECTO,
                                  "La ortofoto publicada corresponde con lo que declara el reporte "
                                  "y cubre el área de sus imágenes."))
    return hallazgos


def nombre_de_archivo_saneado(nombre: str | None) -> str:
    import re
    if not nombre or not nombre.strip():
        return "reporte.pdf"
    limpio = re.sub(r"[\x00-\x1f\x7f<>\"'\\/]", "", nombre).strip()
    if not limpio:
        return "reporte.pdf"
    return limpio[:200]
