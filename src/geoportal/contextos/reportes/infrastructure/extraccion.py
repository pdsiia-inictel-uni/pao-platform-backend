"""Extracción del PDF (parser determinista) y persistencia en el esquema `rag`.

Toda escritura de un reporte ocurre en UNA transacción. Un reporte a medias
—hechos sí, tabla de detalle no— sería peor que ninguno: las validaciones
cruzadas cuadrarían por casualidad y el chat respondería con total confianza
sobre 60 imágenes de 200.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from psycopg import Connection

from geoportal.contextos.reportes.application.puertos import Inspeccion
from geoportal.contextos.reportes.domain.modelo import motivo_chat_no_disponible
from geoportal.contextos.reportes.infrastructure.parser import parsear
from geoportal.contextos.reportes.infrastructure.parser.modelos import CodigoAdvertencia, Reporte
from geoportal.contextos.reportes.infrastructure.parser.plantilla import CAMPOS

log = logging.getLogger(__name__)

Conexiones = Callable[[], AbstractContextManager[Connection]]
ETIQUETAS = {c.clave: c.etiqueta for c in CAMPOS}

_SQL_IMAGEN = """
INSERT INTO rag.image_result
    (report_id, flight_id, project_id, image_index, filename, usar, estado,
     cobertura_pct, area_m2, arboles_count, geom)
VALUES
    (%(report_id)s, %(flight_id)s, %(project_id)s, %(image_index)s, %(filename)s,
     %(usar)s, %(estado)s, %(cobertura_pct)s, %(area_m2)s, %(arboles_count)s,
     CASE WHEN %(lon)s::double precision IS NULL THEN NULL
          ELSE ST_SetSRID(ST_MakePoint(%(lon)s::double precision, %(lat)s::double precision), 4326)
     END)
"""


def _num(v: Decimal | None) -> float | None:
    return None if v is None else float(v)


def hechos_dto(reporte: Reporte) -> list[dict[str, Any]]:
    return [{"clave": h.fact_key, "etiqueta": ETIQUETAS.get(h.fact_key, h.fact_key),
             "valor": h.fact_value, "valorNumerico": h.numeric_value, "unidad": h.unit,
             "legible": h.confidence > 0, "textoOriginal": h.raw_source_text}
            for h in reporte.summary_facts]


class ExtractorPdf:
    """Implementa `ExtractorDeReportes`."""

    def __init__(self, conexion: Conexiones, relativa: Callable[[Path], str]) -> None:
        self._conexion = conexion
        # La base de datos guarda la ruta RELATIVA al directorio de reportes.
        self._relativa = relativa

    # --- lectura sin persistir ------------------------------------------------------
    def inspeccionar(self, ruta: Path) -> Inspeccion:
        reporte = parsear(ruta)
        if reporte.status != "READY" or reporte.vuelo is None:
            return Inspeccion(ok=False, error_code=reporte.error_code or "SIN_VUELO",
                              error_message=reporte.error_message
                              or "el PDF no declara un vuelo legible",
                              page_count=reporte.page_count)
        v = reporte.vuelo
        estados = [i.estado for i in reporte.image_results]
        return Inspeccion(
            ok=True, flight_code=v.flight_code, zone=v.zone, version=v.version,
            capture_date=v.capture_date, source_folder=v.source_folder,
            template_version=reporte.template_version, generated_at=reporte.generated_at,
            page_count=reporte.page_count, image_count=len(reporte.image_results),
            images_ok=estados.count("OK"), images_failed=estados.count("FALLO"),
            images_pending=estados.count("PENDIENTE"),
            facts=json.loads(json.dumps(hechos_dto(reporte), default=str)),
            assets={a.asset_type: a.filename for a in reporte.assets},
            warnings=[{"codigo": w.codigo, "mensaje": w.mensaje} for w in reporte.warnings],
        )

    # --- ingesta ----------------------------------------------------------------------
    def registrar_pendiente(self, *, external_id: UUID, flight_id: int, project_id: int,
                            ruta: Path, filename: str) -> int:
        import hashlib
        huella = hashlib.sha256(ruta.read_bytes()).hexdigest()
        with self._conexion() as conn:
            conn.execute("DELETE FROM rag.report WHERE flight_id = %s", (flight_id,))
            fila = conn.execute(
                """
                INSERT INTO rag.report (external_id, flight_id, project_id, file_path, filename,
                                        content_hash, status, index_status)
                VALUES (%s, %s, %s, %s, %s, %s, 'PENDING', 'PENDING')
                RETURNING id
                """,
                (external_id, flight_id, project_id, self._relativa(ruta), filename,
                 huella)).fetchone()
        return fila["id"]

    def procesar(self, report_id: int, flight_id: int, project_id: int, ruta: Path) -> bool:
        try:
            with self._conexion() as conn:
                conn.execute("UPDATE rag.report SET status = 'PROCESSING' WHERE id = %s",
                             (report_id,))
            reporte = parsear(ruta)
            extra = self._contrastar_con_el_vuelo(reporte, flight_id)
            with self._conexion() as conn:
                self._guardar(conn, report_id, flight_id, project_id, reporte, extra)
            log.info("Reporte %s -> %s (%d imágenes, %d advertencias)", report_id, reporte.status,
                     len(reporte.image_results), len(reporte.warnings) + len(extra))
            return reporte.status == "READY"
        except Exception as exc:  # noqa: BLE001 — en segundo plano no hay a quién propagar
            log.exception("Fallo procesando el reporte %s", report_id)
            try:
                with self._conexion() as conn:
                    conn.execute(
                        "UPDATE rag.report SET status = 'FAILED', error_code = 'ERROR_INTERNO', "
                        "error_message = %s, index_status = NULL, processed_at = %s WHERE id = %s",
                        (f"{type(exc).__name__}: {exc}"[:2000], datetime.now(timezone.utc),
                         report_id))
            except Exception:  # noqa: BLE001
                log.exception("Además, no se pudo registrar el fallo del reporte %s", report_id)
            return False

    def _contrastar_con_el_vuelo(self, reporte: Reporte, flight_id: int) -> list[dict]:
        """Detecta el error más caro: subir el reporte del vuelo equivocado."""
        if reporte.status != "READY" or reporte.vuelo is None:
            return []
        with self._conexion() as conn:
            vuelo = conn.execute("SELECT codigo, fecha_captura FROM vuelo WHERE id = %s",
                                 (flight_id,)).fetchone()
        if vuelo is None:
            return []
        avisos: list[dict] = []
        if reporte.vuelo.flight_code and reporte.vuelo.flight_code != vuelo["codigo"]:
            avisos.append({"codigo": CodigoAdvertencia.INCONSISTENCIA_CONTEO,
                           "mensaje": f"el reporte dice ser del vuelo «{reporte.vuelo.flight_code}» "
                                      f"pero se subió al vuelo «{vuelo['codigo']}»",
                           "detalle": {"flight_code_pdf": reporte.vuelo.flight_code,
                                       "flight_code_declarado": vuelo["codigo"]}})
        if (reporte.vuelo.capture_date and vuelo["fecha_captura"]
                and reporte.vuelo.capture_date != vuelo["fecha_captura"]):
            avisos.append({"codigo": CodigoAdvertencia.FECHA_DISCREPANTE,
                           "mensaje": f"la fecha del reporte ({reporte.vuelo.capture_date}) no "
                                      f"coincide con la del vuelo registrado ({vuelo['fecha_captura']})",
                           "detalle": {"fecha_pdf": str(reporte.vuelo.capture_date),
                                       "fecha_declarada": str(vuelo["fecha_captura"])}})
        return avisos

    @staticmethod
    def _guardar(conn: Connection, report_id: int, flight_id: int, project_id: int,
                 reporte: Reporte, extra: list[dict]) -> None:
        for tabla in ("summary_fact", "image_result", "report_asset", "fragmento"):
            conn.execute(f"DELETE FROM rag.{tabla} WHERE report_id = %s", (report_id,))
        advertencias = [asdict(w) for w in reporte.warnings] + extra
        listo = reporte.status == "READY"
        conn.execute(
            """
            UPDATE rag.report
               SET status = %s, error_code = %s, error_message = %s, template_version = %s,
                   generated_at = %s, page_count = %s, raw_text = %s, warnings = %s::jsonb,
                   processed_at = %s, index_status = %s
             WHERE id = %s
            """,
            (reporte.status, reporte.error_code, reporte.error_message, reporte.template_version,
             reporte.generated_at, reporte.page_count, reporte.raw_text or None,
             json.dumps(advertencias, ensure_ascii=False, default=str),
             datetime.now(timezone.utc), "PENDING" if listo else None, report_id))
        if not listo:
            # Plantilla desconocida o PDF ilegible: ni una fila de datos.
            return
        cur = conn.cursor()
        cur.executemany(
            """
            INSERT INTO rag.summary_fact (report_id, flight_id, project_id, fact_key, fact_value,
                                          numeric_value, unit, confidence, raw_source_text)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            [(report_id, flight_id, project_id, h.fact_key, h.fact_value, h.numeric_value, h.unit,
              h.confidence, h.raw_source_text) for h in reporte.summary_facts])
        cur.executemany(_SQL_IMAGEN, [
            {"report_id": report_id, "flight_id": flight_id, "project_id": project_id,
             "image_index": i.image_index, "filename": i.filename, "usar": i.usar,
             "estado": i.estado, "cobertura_pct": i.cobertura_pct, "area_m2": i.area_m2,
             "arboles_count": i.arboles_count, "lat": i.lat, "lon": i.lon}
            for i in reporte.image_results])
        if reporte.assets:
            cur.executemany(
                "INSERT INTO rag.report_asset (report_id, asset_type, filename) VALUES (%s, %s, %s)",
                [(report_id, a.asset_type, a.filename) for a in reporte.assets])

    def eliminar_reporte(self, flight_id: int) -> tuple[UUID, str] | None:
        with self._conexion() as conn:
            fila = conn.execute("DELETE FROM rag.report WHERE flight_id = %s "
                                "RETURNING external_id, file_path", (flight_id,)).fetchone()
        return (fila["external_id"], fila["file_path"]) if fila else None

    # --- consultas --------------------------------------------------------------------
    def estado(self, flight_id: int) -> dict[str, Any] | None:
        with self._conexion() as conn:
            return conn.execute(
                """
                SELECT r.external_id AS "reportId", r.status, r.error_code AS "errorCode",
                       r.error_message AS "errorMessage", r.warnings,
                       r.processed_at AS "processedAt", r.uploaded_at AS "uploadedAt",
                       r.template_version AS "templateVersion", r.filename,
                       r.page_count AS "pageCount", r.generated_at AS "generatedAt",
                       r.index_status AS "indexStatus", r.index_error AS "indexError",
                       r.indexed_at AS "indexedAt", r.fragment_count AS "fragmentCount"
                  FROM rag.report r WHERE r.flight_id = %s
                """, (flight_id,)).fetchone()

    def reporte_listo(self, flight_id: int) -> dict[str, Any] | None:
        with self._conexion() as conn:
            return conn.execute(
                "SELECT id, external_id, project_id, file_path, page_count, index_status "
                "FROM rag.report WHERE flight_id = %s AND status = 'READY'",
                (flight_id,)).fetchone()

    def vuelos(self, project_id: int) -> list[dict[str, Any]]:
        with self._conexion() as conn:
            filas = conn.execute(
                """
                SELECT v.id AS "flightId", v.codigo AS "flightCode", v.zona AS zone,
                       v.version, v.fecha_captura AS "captureDate", r.status AS "reportStatus",
                       r.external_id AS "reportId", r.processed_at AS "processedAt",
                       r.index_status AS "indexStatus", r.page_count AS "pageCount"
                  FROM vuelo v
                  LEFT JOIN rag.report r ON r.flight_id = v.id
                 WHERE v.proyecto_id = %s
                 ORDER BY v.fecha_captura DESC NULLS LAST, v.codigo
                """, (project_id,)).fetchall()
        for f in filas:
            f["chatDisponible"] = (f["reportStatus"] is not None and motivo_chat_no_disponible(
                f["reportStatus"], f["indexStatus"]) is None)
        return filas

    def geojson(self, flight_id: int) -> dict[str, Any]:
        with self._conexion() as conn:
            filas = conn.execute(
                """
                SELECT i.image_index, i.filename, i.estado, i.usar, i.cobertura_pct, i.area_m2,
                       i.arboles_count, ST_AsGeoJSON(i.geom)::json AS geometry
                  FROM rag.image_result i
                 WHERE i.flight_id = %s AND i.geom IS NOT NULL
                 ORDER BY i.image_index
                """, (flight_id,)).fetchall()
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": f["image_index"], "geometry": f["geometry"],
             "properties": {"image_index": f["image_index"], "filename": f["filename"],
                            "estado": f["estado"], "usar": f["usar"],
                            "cobertura_pct": _num(f["cobertura_pct"]),
                            "area_m2": _num(f["area_m2"]), "arboles_count": f["arboles_count"]}}
            for f in filas]}

    def hechos(self, flight_id: int) -> list[dict[str, Any]]:
        with self._conexion() as conn:
            return conn.execute(
                """
                SELECT fact_key AS "factKey", fact_value AS "factValue",
                       numeric_value AS "numericValue", unit, confidence,
                       raw_source_text AS "rawSourceText"
                  FROM rag.summary_fact WHERE flight_id = %s ORDER BY id
                """, (flight_id,)).fetchall()

    def assets(self, flight_id: int) -> dict[str, str]:
        with self._conexion() as conn:
            filas = conn.execute(
                "SELECT a.asset_type, a.filename FROM rag.report_asset a "
                "JOIN rag.report r ON r.id = a.report_id WHERE r.flight_id = %s "
                "ORDER BY a.asset_type", (flight_id,)).fetchall()
        return {f["asset_type"]: f["filename"] for f in filas}

    def recuadro(self, flight_id: int) -> dict[str, float] | None:
        with self._conexion() as conn:
            fila = conn.execute(
                """
                SELECT ST_XMin(e) AS "minLon", ST_YMin(e) AS "minLat",
                       ST_XMax(e) AS "maxLon", ST_YMax(e) AS "maxLat"
                  FROM (SELECT ST_Extent(geom)::geometry AS e FROM rag.image_result
                         WHERE flight_id = %s AND geom IS NOT NULL) s
                """, (flight_id,)).fetchone()
        if fila is None or fila["minLon"] is None:
            return None
        return {k: float(v) for k, v in fila.items()}
