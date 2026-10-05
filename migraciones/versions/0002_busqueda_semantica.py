"""Búsqueda semántica sobre el reporte: fragmentos con embeddings (pgvector).

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-05

QUÉ AÑADE
--------------------------------------------------------------------------
· rag.fragmento: el reporte troceado en unidades recuperables —texto de cada
  página, la ficha del vuelo, el resumen, una fila por imagen y los archivos
  declarados—, cada una con su vector. Es el índice del chat.
· rag.report.index_*: estado de la indexación, separado del de la extracción.
  Un reporte puede estar extraído (READY) y aún sin indexar, o con la
  indexación fallida porque el modelo de embeddings no respondía. El chat
  exige las dos cosas.
· rag.chat_message: el tipo de fuente SEMANTICO y las fuentes citadas.

POR QUÉ LA DIMENSIÓN ES FIJA
--------------------------------------------------------------------------
Un índice HNSW necesita una dimensión declarada. Se toma de la configuración
(APP_RAG_DIMENSION, 768 para embeddinggemma). Cambiar de modelo de embeddings
a otro de distinta dimensión exige una migración nueva y reindexar: mezclar
vectores de dos modelos en una columna daría distancias sin sentido.
"""

from __future__ import annotations

from alembic import op

from geoportal.compartido.infrastructure.config import ajustes

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    dimension = ajustes().app_rag_dimension
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.execute(f"""
        CREATE TABLE rag.fragmento (
            id           BIGSERIAL PRIMARY KEY,
            report_id    BIGINT NOT NULL REFERENCES rag.report(id) ON DELETE CASCADE,
            flight_id    BIGINT NOT NULL REFERENCES public.vuelo(id) ON DELETE CASCADE,
            project_id   BIGINT NOT NULL REFERENCES public.proyecto(id) ON DELETE CASCADE,
            tipo         TEXT NOT NULL,
            orden        INT NOT NULL,
            pagina       INT,
            image_index  INT,
            texto        TEXT NOT NULL,
            metadatos    JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            embedding    vector({dimension}) NOT NULL,
            CONSTRAINT uk_fragmento_orden UNIQUE (report_id, orden),
            CONSTRAINT ck_fragmento_tipo CHECK (
                tipo IN ('VUELO', 'RESUMEN', 'PAGINA', 'IMAGEN', 'ARCHIVOS')),
            CONSTRAINT ck_fragmento_texto CHECK (length(texto) > 0)
        )""")
    op.execute("CREATE INDEX idx_fragmento_report ON rag.fragmento (report_id)")
    op.execute("CREATE INDEX idx_fragmento_flight ON rag.fragmento (flight_id)")
    # Distancia coseno: la que usan los modelos de embeddings de texto.
    op.execute("CREATE INDEX idx_fragmento_embedding ON rag.fragmento "
               "USING hnsw (embedding vector_cosine_ops)")

    op.execute("""
        ALTER TABLE rag.report
            ADD COLUMN index_status   TEXT,
            ADD COLUMN index_error    TEXT,
            ADD COLUMN indexed_at     TIMESTAMPTZ,
            ADD COLUMN fragment_count INT,
            ADD CONSTRAINT ck_report_index_status CHECK (
                index_status IS NULL OR index_status IN ('PENDING', 'INDEXING', 'READY', 'FAILED'))
        """)

    op.execute("""
        ALTER TABLE rag.chat_message
            ADD COLUMN sources JSONB,
            ADD CONSTRAINT ck_message_source CHECK (
                source_type IS NULL OR source_type IN ('SEMANTICO', 'SIN_CONTEXTO'))
        """)


def downgrade() -> None:
    op.execute("ALTER TABLE rag.chat_message DROP CONSTRAINT IF EXISTS ck_message_source, "
               "DROP COLUMN IF EXISTS sources")
    op.execute("ALTER TABLE rag.report DROP CONSTRAINT IF EXISTS ck_report_index_status, "
               "DROP COLUMN IF EXISTS index_status, DROP COLUMN IF EXISTS index_error, "
               "DROP COLUMN IF EXISTS indexed_at, DROP COLUMN IF EXISTS fragment_count")
    op.execute("DROP TABLE IF EXISTS rag.fragmento")
