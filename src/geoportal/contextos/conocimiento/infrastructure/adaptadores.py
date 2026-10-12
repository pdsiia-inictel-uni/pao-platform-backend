"""Adaptadores de la búsqueda semántica: fuente, embeddings, índice pgvector,
redactor y conversaciones."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pdfplumber
from psycopg import Connection

from geoportal.compartido.infrastructure.ollama import Ollama
from geoportal.contextos.conocimiento.application.puertos import Acierto
from geoportal.contextos.conocimiento.domain.fragmentos import (
    FilaImagen,
    Fragmento,
    Hecho,
    ReporteParaIndexar,
)
from geoportal.contextos.reportes.infrastructure.parser.plantilla import SECCION_2, SECCION_3

log = logging.getLogger(__name__)

Conexiones = Callable[[], AbstractContextManager[Connection]]

_SECCIONES = {**{c.clave: "Resumen del procesamiento" for c in SECCION_2},
              **{c.clave: "Resultados globales" for c in SECCION_3}}
_POR_DEFECTO = "Parámetros usados"


def _vector(valores: list[float]) -> str:
    """Literal de pgvector. Se pasa como texto y se convierte con ::vector, sin
    depender de que el adaptador de tipos esté registrado en la conexión."""
    return "[" + ",".join(repr(float(v)) for v in valores) + "]"


def textos_de_paginas(ruta: Path) -> list[str]:
    with pdfplumber.open(ruta) as pdf:
        return [(pagina.extract_text() or "") for pagina in pdf.pages]


class FuenteSql:
    """Implementa `FuenteDeReportes`: lo extraído en `rag` + el texto de cada página."""

    def __init__(self, conexion: Conexiones, etiquetas: dict[str, str],
                 absoluta: Callable[[str], Path]) -> None:
        self._conexion = conexion
        self._etiquetas = etiquetas
        self._absoluta = absoluta

    def cargar(self, report_id: int) -> ReporteParaIndexar:
        with self._conexion() as conn:
            r = conn.execute(
                """
                SELECT r.file_path, r.filename, r.generated_at, r.flight_id,
                       v.codigo, v.zona, v.version, v.fecha_captura, v.carpeta_origen
                  FROM rag.report r JOIN vuelo v ON v.id = r.flight_id
                 WHERE r.id = %s
                """, (report_id,)).fetchone()
            if r is None:
                raise LookupError(f"el reporte {report_id} no existe")
            hechos = conn.execute(
                "SELECT fact_key, fact_value, numeric_value, unit, confidence, raw_source_text "
                "FROM rag.summary_fact WHERE report_id = %s ORDER BY id", (report_id,)).fetchall()
            imagenes = conn.execute(
                """
                SELECT image_index, filename, usar, estado, cobertura_pct, area_m2, arboles_count,
                       ST_Y(geom) AS lat, ST_X(geom) AS lon
                  FROM rag.image_result WHERE report_id = %s ORDER BY image_index
                """, (report_id,)).fetchall()
            archivos = conn.execute(
                "SELECT asset_type, filename FROM rag.report_asset WHERE report_id = %s "
                "ORDER BY asset_type", (report_id,)).fetchall()
        return ReporteParaIndexar(
            codigo_vuelo=r["codigo"], zona=r["zona"], version=r["version"],
            fecha_captura=r["fecha_captura"], carpeta_origen=r["carpeta_origen"],
            generado_en=r["generated_at"], nombre_archivo=r["filename"],
            paginas=textos_de_paginas(self._absoluta(r["file_path"])),
            hechos=[Hecho(h["fact_key"], self._etiquetas.get(h["fact_key"], h["fact_key"]),
                          _SECCIONES.get(h["fact_key"], _POR_DEFECTO), h["fact_value"],
                          h["numeric_value"], h["unit"], h["confidence"] > 0, h["raw_source_text"])
                    for h in hechos],
            imagenes=[FilaImagen(i["image_index"], i["filename"], i["usar"], i["estado"],
                                 i["cobertura_pct"], i["area_m2"], i["arboles_count"], i["lat"],
                                 i["lon"]) for i in imagenes],
            archivos={a["asset_type"]: a["filename"] for a in archivos},
        )

    def marcar_indice(self, report_id: int, estado: str, error: str | None = None,
                      fragmentos: int | None = None) -> None:
        with self._conexion() as conn:
            conn.execute(
                """
                UPDATE rag.report
                   SET index_status = %s, index_error = %s, fragment_count = %s,
                       indexed_at = CASE WHEN %s = 'READY' THEN now() ELSE indexed_at END
                 WHERE id = %s
                """, (estado, error, fragmentos, estado, report_id))


class EmbeddingsOllama:
    """Implementa `Embeddings` con embeddinggemma.

    Ese modelo está entrenado con prefijos de tarea distintos para la pregunta y
    para el documento; usarlos mejora la recuperación de forma apreciable.
    """

    def __init__(self, ollama: Ollama, dimension: int) -> None:
        self._ollama = ollama
        self._dimension = dimension

    def _comprobar(self, vectores: list[list[float]]) -> list[list[float]]:
        for v in vectores:
            if len(v) != self._dimension:
                raise ValueError(f"el modelo de embeddings devolvió {len(v)} dimensiones y el "
                                 f"índice espera {self._dimension} (APP_RAG_DIMENSION)")
        return vectores

    def de_documentos(self, fragmentos: list[Fragmento]) -> list[list[float]]:
        return self._comprobar(self._ollama.embeddings(
            [f"title: {f.titulo} | text: {f.texto}" for f in fragmentos]))

    def de_consulta(self, pregunta: str) -> list[float]:
        return self._comprobar(self._ollama.embeddings(
            [f"task: question answering | query: {pregunta}"], timeout=30))[0]


class IndiceSql:
    """Implementa `IndiceVectorial` sobre `rag.fragmento` (HNSW, distancia coseno)."""

    def __init__(self, conexion: Conexiones) -> None:
        self._conexion = conexion

    def reemplazar(self, report_id: int, flight_id: int, project_id: int,
                   fragmentos: list[Fragmento], vectores: list[list[float]]) -> None:
        if len(fragmentos) != len(vectores):
            raise ValueError("hay distinto número de fragmentos que de vectores")
        with self._conexion() as conn:
            conn.execute("DELETE FROM rag.fragmento WHERE report_id = %s", (report_id,))
            conn.cursor().executemany(
                """
                INSERT INTO rag.fragmento (report_id, flight_id, project_id, tipo, orden, pagina,
                                           image_index, texto, metadatos, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::vector)
                """,
                [(report_id, flight_id, project_id, f.tipo, f.orden, f.pagina, f.image_index,
                  f"{f.titulo}\n{f.texto}" if f.tipo != "PAGINA" else f.texto,
                  json.dumps({**f.metadatos, "titulo": f.titulo}, ensure_ascii=False, default=str),
                  _vector(v)) for f, v in zip(fragmentos, vectores)])

    def buscar(self, flight_id: int, vector: list[float], k: int) -> list[Acierto]:
        """Siempre filtrado por vuelo: ninguna búsqueda puede devolver fragmentos
        de otro reporte, ni de otro proyecto."""
        with self._conexion() as conn:
            filas = conn.execute(
                """
                SELECT id, tipo, pagina, image_index, texto, metadatos,
                       embedding <=> %s::vector AS distancia
                  FROM rag.fragmento
                 WHERE flight_id = %s
                 ORDER BY embedding <=> %s::vector
                 LIMIT %s
                """, (_vector(vector), flight_id, _vector(vector), k)).fetchall()
        return [Acierto(f["id"], f["tipo"], f["metadatos"].get("titulo", f["tipo"]), f["texto"],
                        f["pagina"], f["image_index"], f["metadatos"], float(f["distancia"]))
                for f in filas]


class RedactorOllama:
    def __init__(self, ollama: Ollama) -> None:
        self._ollama = ollama

    def en_streaming(self, sistema: str, usuario: str) -> Iterator[str]:
        return self._ollama.chat_en_streaming(
            [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
            temperatura=0.1, maximo=500)


class ConversacionesSql:
    def __init__(self, conexion: Conexiones) -> None:
        self._conexion = conexion

    def asegurar_sesion(self, project_id: int, flight_id: int, session_id: int | None) -> int:
        with self._conexion() as conn:
            if session_id is not None:
                fila = conn.execute("SELECT id FROM rag.chat_session WHERE id = %s AND flight_id = %s",
                                    (session_id, flight_id)).fetchone()
                if fila is not None:
                    return fila["id"]
                log.info("La sesión %s no pertenece al vuelo %s; se abre una nueva",
                         session_id, flight_id)
            return conn.execute("INSERT INTO rag.chat_session (project_id, flight_id) "
                                "VALUES (%s, %s) RETURNING id",
                                (project_id, flight_id)).fetchone()["id"]

    def historial(self, session_id: int, turnos: int) -> list[tuple[str, str]]:
        with self._conexion() as conn:
            filas = conn.execute("SELECT role, content FROM rag.chat_message WHERE session_id = %s "
                                 "ORDER BY id DESC LIMIT %s", (session_id, turnos * 2)).fetchall()
        pares: list[tuple[str, str]] = []
        pendiente: str | None = None
        for f in reversed(filas):
            if f["role"] == "user":
                pendiente = f["content"]
            elif pendiente is not None:
                pares.append((pendiente, f["content"]))
                pendiente = None
        return pares[-turnos:]

    def registrar(self, session_id: int, rol: str, contenido: str, *,
                  source_type: str | None = None, latency_ms: int | None = None,
                  sources: list[dict[str, Any]] | None = None) -> None:
        with self._conexion() as conn:
            conn.execute(
                "INSERT INTO rag.chat_message (session_id, role, content, source_type, latency_ms, "
                "sources) VALUES (%s, %s, %s, %s, %s, %s::jsonb)",
                (session_id, rol, contenido, source_type, latency_ms,
                 json.dumps(sources, ensure_ascii=False, default=str) if sources is not None
                 else None))
