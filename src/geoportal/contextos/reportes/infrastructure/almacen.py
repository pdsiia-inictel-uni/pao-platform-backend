"""PDF de reportes en disco: definitivos, archivados y en espera de confirmación.

    {APP_REPORTES_DIRECTORIO}/{proyecto}/{uuid}.pdf                    reporte vigente
    {APP_REPORTES_DIRECTORIO}/{proyecto}/{uuid}.{AAAAMMDD-HHMMSS}.pdf  reporte sustituido
    {APP_REPORTES_DIRECTORIO}/_previas/{token}.pdf + .json             vista previa sin confirmar

La carpeta está FUERA del backend y la base de datos guarda la ruta relativa a
ella, de modo que puede trasladarse sin que los reportes dejen de encontrarse.

Ninguno de estos directorios se sirve por HTTP directamente: las páginas de una
vista previa se entregan RENDERIZADAS como PNG por un endpoint que comprueba el
proyecto y el token.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO
from uuid import UUID, uuid4

from geoportal.contextos.reportes.application.puertos import Previa, ReporteAlmacenado
from geoportal.contextos.reportes.domain.modelo import MAGICO_PDF, ReporteRechazado, es_pdf

log = logging.getLogger(__name__)

_BLOQUE = 64 * 1024
_PREVIAS = "_previas"


def _copiar_pdf(contenido: BinaryIO, destino: Path, limite: int) -> tuple[str, int]:
    huella = hashlib.sha256()
    total = 0
    comprobado = False
    try:
        with destino.open("wb") as salida:
            while bloque := contenido.read(_BLOQUE):
                if not comprobado:
                    if len(bloque) < len(MAGICO_PDF):
                        raise ReporteRechazado("El archivo es demasiado pequeño para ser un PDF.")
                    if not es_pdf(bloque):
                        raise ReporteRechazado(
                            "El contenido del archivo no es un PDF, aunque su nombre lo parezca. "
                            "Suba el reporte de resultados en formato PDF.")
                    comprobado = True
                total += len(bloque)
                if total > limite:
                    raise ReporteRechazado("El reporte supera el tamaño máximo permitido.")
                huella.update(bloque)
                salida.write(bloque)
        if total == 0:
            raise ReporteRechazado("El archivo recibido está vacío.")
        return huella.hexdigest(), total
    except BaseException:
        destino.unlink(missing_ok=True)
        raise


class AlmacenDeReportesEnDisco:
    def __init__(self, directorio: Path) -> None:
        self.directorio = directorio.resolve()
        (self.directorio / _PREVIAS).mkdir(parents=True, exist_ok=True)
        log.info("Directorio de reportes: %s", self.directorio)

    def _carpeta(self, proyecto_id: int) -> Path:
        carpeta = self.directorio / str(int(proyecto_id))
        carpeta.mkdir(parents=True, exist_ok=True)
        return carpeta

    def guardar(self, proyecto_id: int, reporte_id: UUID, contenido: BinaryIO,
                limite_bytes: int) -> ReporteAlmacenado:
        carpeta = self._carpeta(proyecto_id)
        temporal = carpeta / f"{reporte_id}.pdf.parcial"
        sha, total = _copiar_pdf(contenido, temporal, limite_bytes)
        destino = carpeta / f"{reporte_id}.pdf"
        temporal.replace(destino)
        return ReporteAlmacenado(destino, sha, total)

    def relativa(self, ruta: Path) -> str:
        """Ruta que se guarda en la base de datos: relativa al directorio de
        reportes («4/uuid.pdf»). Así la carpeta puede moverse —a otro disco, a otro
        servidor— sin que los reportes ya registrados dejen de encontrarse."""
        return ruta.resolve().relative_to(self.directorio).as_posix()

    def absoluta(self, relativa: str) -> Path:
        """Resuelve una ruta guardada, confinada al directorio de reportes."""
        ruta = (self.directorio / relativa).resolve()
        if not ruta.is_relative_to(self.directorio):
            raise PermissionError(f"ruta de reporte fuera del directorio: {relativa}")
        return ruta

    def ruta_de(self, proyecto_id: int, reporte_id: UUID) -> Path | None:
        ruta = self.directorio / str(int(proyecto_id)) / f"{reporte_id}.pdf"
        return ruta if ruta.is_file() else None

    def archivar(self, proyecto_id: int, reporte_id: UUID) -> Path | None:
        actual = self.ruta_de(proyecto_id, reporte_id)
        if actual is None:
            return None
        marca = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        archivado = actual.with_name(f"{reporte_id}.{marca}.pdf")
        actual.replace(archivado)
        log.info("Reporte anterior archivado en %s", archivado.name)
        return archivado

    def eliminar(self, proyecto_id: int, reporte_id: UUID) -> None:
        ruta = self.ruta_de(proyecto_id, reporte_id)
        if ruta is not None:
            ruta.unlink(missing_ok=True)

    # --- vista previa -------------------------------------------------------------
    def _rutas_previa(self, token: UUID) -> tuple[Path, Path]:
        base = self.directorio / _PREVIAS / str(token)
        return base.with_suffix(".pdf"), base.with_suffix(".json")

    def guardar_previa(self, proyecto_id: int, contenido: BinaryIO, nombre_original: str,
                       limite_bytes: int) -> Previa:
        token = uuid4()
        pdf, _ = self._rutas_previa(token)
        sha, total = _copiar_pdf(contenido, pdf, limite_bytes)
        previa = Previa(token, proyecto_id, pdf, nombre_original, sha, total,
                        datetime.now(timezone.utc), {})
        self.anotar_previa(previa)
        return previa

    def anotar_previa(self, previa: Previa) -> None:
        _, meta = self._rutas_previa(previa.token)
        meta.write_text(json.dumps({
            "proyectoId": previa.proyecto_id, "nombreOriginal": previa.nombre_original,
            "sha256": previa.sha256, "tamanoBytes": previa.tamano_bytes,
            "creadaEn": previa.creada_en.isoformat(), "inspeccion": previa.inspeccion,
        }, ensure_ascii=False, default=str), encoding="utf-8")

    def previa(self, proyecto_id: int, token: UUID) -> Previa | None:
        pdf, meta = self._rutas_previa(token)
        if not pdf.is_file() or not meta.is_file():
            return None
        datos = json.loads(meta.read_text(encoding="utf-8"))
        # Un token de OTRO proyecto se trata como inexistente.
        if datos.get("proyectoId") != proyecto_id:
            return None
        return Previa(token, proyecto_id, pdf, datos["nombreOriginal"], datos["sha256"],
                      datos["tamanoBytes"], datetime.fromisoformat(datos["creadaEn"]),
                      datos.get("inspeccion") or {})

    def promover_previa(self, previa: Previa, reporte_id: UUID) -> ReporteAlmacenado:
        destino = self._carpeta(previa.proyecto_id) / f"{reporte_id}.pdf"
        previa.ruta.replace(destino)
        self._borrar_previa(previa.token)
        return ReporteAlmacenado(destino, previa.sha256, previa.tamano_bytes)

    def descartar_previa(self, proyecto_id: int, token: UUID) -> bool:
        if self.previa(proyecto_id, token) is None:
            return False
        self._borrar_previa(token)
        return True

    def _borrar_previa(self, token: UUID) -> None:
        for ruta in self._rutas_previa(token):
            ruta.unlink(missing_ok=True)
        for png in (self.directorio / _PREVIAS).glob(f"{token}.p*.png"):
            png.unlink(missing_ok=True)

    def purgar_previas(self, mas_antiguas_que_minutos: int) -> int:
        limite = time.time() - mas_antiguas_que_minutos * 60
        purgadas = 0
        for meta in (self.directorio / _PREVIAS).glob("*.json"):
            try:
                if meta.stat().st_mtime < limite:
                    self._borrar_previa(UUID(meta.stem))
                    purgadas += 1
            except (OSError, ValueError):
                continue
        return purgadas

    def eliminar_del_proyecto(self, proyecto_id: int) -> int:
        import shutil
        carpeta = self.directorio / str(int(proyecto_id))
        borrados = len(list(carpeta.glob("*.pdf"))) if carpeta.is_dir() else 0
        shutil.rmtree(carpeta, ignore_errors=True)
        # Vistas previas sin confirmar del mismo proyecto.
        for meta in (self.directorio / _PREVIAS).glob("*.json"):
            try:
                if json.loads(meta.read_text(encoding="utf-8")).get("proyectoId") == proyecto_id:
                    self._borrar_previa(UUID(meta.stem))
                    borrados += 1
            except (OSError, ValueError):
                continue
        return borrados

    def directorio_de_previas(self) -> Path:
        return self.directorio / _PREVIAS
