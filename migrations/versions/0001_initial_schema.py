"""Initial schema: catalog, projects, flights, uploads and the `rag` schema.

Revision ID: 0001
Revises:
Create Date: 2026-10-13

Naming: tables in plural snake_case, columns in snake_case.

  · public: curated catalog (raster_layers, raster_layer_bands, plots),
            projects, flights, uploads and upload_bands.
  · rag:    the extracted report (reports, summary_facts, image_results,
            report_assets), the semantic index (fragments, pgvector) and the
            chat (chat_sessions, chat_messages).

Every CHECK constraint is a domain invariant also enforced by the engine (NULL
is not 0, no confidence means no value, the slug cannot alter a URL…). If a
future change of the code violated one, the INSERT would fail instead of
silently corrupting the data.

WHY THE VECTOR DIMENSION IS FIXED
--------------------------------------------------------------------------
An HNSW index needs a declared dimension. It is taken from the configuration
(APP_RAG_DIMENSION, 768 for embeddinggemma). Switching to an embedding model of a
different dimension requires a new migration and reindexing: mixing vectors of
two models in one column would give meaningless distances.
"""

from __future__ import annotations

from alembic import op

from geoportal.shared.infrastructure.configuration import settings

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SLUG = r"'^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$'"


def upgrade() -> None:
    dimension = settings().app_rag_dimension
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # ------------------------------------------------------------------------
    #  Curated catalog
    # ------------------------------------------------------------------------
    op.execute(f"""
        CREATE TABLE raster_layers (
            id            BIGSERIAL     PRIMARY KEY,
            slug          VARCHAR(64)   NOT NULL,
            workspace     VARCHAR(64)   NOT NULL,
            layer_name    VARCHAR(64)   NOT NULL,
            title         VARCHAR(255)  NOT NULL,
            description   TEXT,
            native_srid   INTEGER       NOT NULL,
            extent_4326   geometry(Polygon, 4326) NOT NULL,
            gsd_cm        NUMERIC(10, 2),
            captured_on   DATE,
            sensor        VARCHAR(128),
            -- Born FALSE: a freshly loaded layer is not published by itself.
            is_published  BOOLEAN       NOT NULL DEFAULT FALSE,
            created_at    TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
            CONSTRAINT uk_raster_layers_slug UNIQUE (slug),
            CONSTRAINT uk_raster_layers_name UNIQUE (workspace, layer_name),
            CONSTRAINT ck_raster_layers_slug CHECK (slug ~ {SLUG}),
            CONSTRAINT ck_raster_layers_slug_not_reserved CHECK (slug NOT LIKE 'upload-%'),
            CONSTRAINT ck_raster_layers_srid CHECK (native_srid > 0),
            CONSTRAINT ck_raster_layers_gsd CHECK (gsd_cm IS NULL OR gsd_cm > 0)
        )""")
    op.execute("CREATE INDEX ix_raster_layers_extent ON raster_layers USING GIST (extent_4326)")
    op.execute("CREATE INDEX ix_raster_layers_published ON raster_layers "
               "(captured_on DESC, id DESC) WHERE is_published")

    op.execute("""
        CREATE TABLE raster_layer_bands (
            id               BIGSERIAL    PRIMARY KEY,
            raster_layer_id  BIGINT       NOT NULL REFERENCES raster_layers (id) ON DELETE CASCADE,
            name             VARCHAR(32)  NOT NULL,
            band_index       SMALLINT     NOT NULL,
            CONSTRAINT uk_raster_layer_bands UNIQUE (raster_layer_id, name),
            CONSTRAINT ck_raster_layer_bands_index CHECK (band_index >= 0)
        )""")
    op.execute("CREATE INDEX ix_raster_layer_bands_layer ON raster_layer_bands (raster_layer_id)")

    op.execute("""
        CREATE TABLE plots (
            id               BIGSERIAL    PRIMARY KEY,
            raster_layer_id  BIGINT       NOT NULL REFERENCES raster_layers (id) ON DELETE CASCADE,
            code             VARCHAR(64)  NOT NULL,
            name             VARCHAR(255),
            geom             geometry(Polygon, 4326) NOT NULL,
            -- Derived from the polygon: no figure contradicting it can remain.
            area_ha          NUMERIC(14, 4)
                GENERATED ALWAYS AS (ST_Area(geom::geography) / 10000.0) STORED,
            CONSTRAINT uk_plots_code UNIQUE (raster_layer_id, code)
        )""")
    op.execute("CREATE INDEX ix_plots_layer ON plots (raster_layer_id)")
    op.execute("CREATE INDEX ix_plots_geom ON plots USING GIST (geom)")

    # ------------------------------------------------------------------------
    #  Projects and flights
    # ------------------------------------------------------------------------
    op.execute(f"""
        CREATE TABLE projects (
            id           BIGSERIAL     PRIMARY KEY,
            slug         VARCHAR(64)   NOT NULL,
            name         VARCHAR(255)  NOT NULL,
            description  TEXT,
            created_at   TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
            CONSTRAINT uk_projects_slug UNIQUE (slug),
            CONSTRAINT ck_projects_slug CHECK (slug ~ {SLUG}),
            CONSTRAINT ck_projects_slug_not_reserved CHECK (slug NOT LIKE 'upload-%')
        )""")

    op.execute("""
        CREATE TABLE flights (
            id             BIGSERIAL     PRIMARY KEY,
            project_id     BIGINT        NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            -- Extracted from the image folder the PDF declares; never made up.
            code           VARCHAR(64)   NOT NULL,
            zone           VARCHAR(16),
            version        VARCHAR(16),
            captured_on    DATE,
            source_folder  VARCHAR(255),
            created_at     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
            CONSTRAINT uk_flights_code UNIQUE (project_id, code),
            CONSTRAINT ck_flights_code CHECK (code ~ '^[a-z0-9][a-z0-9._-]{0,62}[a-z0-9]$')
        )""")
    op.execute("CREATE INDEX ix_flights_project ON flights (project_id)")
    op.execute("CREATE INDEX ix_flights_date ON flights (project_id, captured_on DESC)")

    # ------------------------------------------------------------------------
    #  Uploaded layers
    # ------------------------------------------------------------------------
    op.execute(f"""
        CREATE TABLE uploads (
            id            BIGSERIAL     PRIMARY KEY,
            -- Capability URL: «upload-» + 26 random characters.
            slug          VARCHAR(64)   NOT NULL,
            workspace     VARCHAR(64)   NOT NULL,
            layer_name    VARCHAR(64)   NOT NULL,
            -- Presentation only, derived and sanitized from the original name.
            title         VARCHAR(255)  NOT NULL,
            native_srid   INTEGER       NOT NULL,
            extent_4326   geometry(Polygon, 4326) NOT NULL,
            gsd_cm        NUMERIC(10, 2),
            file_sha256   VARCHAR(64)   NOT NULL,
            size_bytes    BIGINT        NOT NULL,
            source_ip     VARCHAR(45),
            created_at    TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
            -- ON DELETE SET NULL: deleting the row of the flight or of the project
            -- cannot take away a layer that is still published in GeoServer; the
            -- orderly withdrawal is done by the application.
            flight_id     BIGINT REFERENCES flights (id) ON DELETE SET NULL,
            project_id    BIGINT REFERENCES projects (id) ON DELETE SET NULL,
            product_type  VARCHAR(32)   NOT NULL DEFAULT 'ORTHOMOSAIC',
            data_type     VARCHAR(16),
            CONSTRAINT uk_uploads_slug   UNIQUE (slug),
            CONSTRAINT uk_uploads_name   UNIQUE (workspace, layer_name),
            CONSTRAINT ck_uploads_slug   CHECK (slug ~ {SLUG}),
            CONSTRAINT ck_uploads_prefix CHECK (slug LIKE 'upload-%'),
            CONSTRAINT ck_uploads_srid   CHECK (native_srid > 0),
            CONSTRAINT ck_uploads_gsd    CHECK (gsd_cm IS NULL OR gsd_cm > 0),
            CONSTRAINT ck_uploads_size   CHECK (size_bytes > 0),
            CONSTRAINT ck_uploads_product_type CHECK (product_type IN
                ('ORTHOMOSAIC', 'VEGETATION_INDEX', 'HEATMAP', 'SATELLITE_IMAGE'))
        )""")
    op.execute("CREATE INDEX ix_uploads_extent ON uploads USING GIST (extent_4326)")
    op.execute("CREATE INDEX ix_uploads_source ON uploads (source_ip)")
    op.execute("CREATE INDEX ix_uploads_flight ON uploads (flight_id) WHERE flight_id IS NOT NULL")
    op.execute("CREATE INDEX ix_uploads_project ON uploads (project_id) WHERE project_id IS NOT NULL")

    op.execute("""
        CREATE TABLE upload_bands (
            id          BIGSERIAL    PRIMARY KEY,
            upload_id   BIGINT       NOT NULL REFERENCES uploads (id) ON DELETE CASCADE,
            name        VARCHAR(32)  NOT NULL,
            band_index  SMALLINT     NOT NULL,
            CONSTRAINT uk_upload_bands UNIQUE (upload_id, name),
            CONSTRAINT ck_upload_bands_index CHECK (band_index >= 0)
        )""")
    op.execute("CREATE INDEX ix_upload_bands_upload ON upload_bands (upload_id)")

    # ------------------------------------------------------------------------
    #  rag schema: the extracted report
    # ------------------------------------------------------------------------
    op.execute("CREATE SCHEMA IF NOT EXISTS rag")

    op.execute("""
        CREATE TABLE rag.reports (
            id                BIGSERIAL PRIMARY KEY,
            external_id       UUID NOT NULL UNIQUE,
            flight_id         BIGINT NOT NULL REFERENCES public.flights (id) ON DELETE CASCADE,
            project_id        BIGINT NOT NULL REFERENCES public.projects (id) ON DELETE CASCADE,
            file_path         TEXT NOT NULL,
            filename          TEXT NOT NULL,
            content_hash      CHAR(64) NOT NULL,
            template_version  TEXT,
            generated_at      TIMESTAMPTZ,
            status            TEXT NOT NULL DEFAULT 'PENDING',
            error_code        TEXT,
            error_message     TEXT,
            -- Complete raw text: allows reprocessing without asking for the file again.
            raw_text          TEXT,
            warnings          JSONB NOT NULL DEFAULT '[]'::jsonb,
            page_count        INT,
            uploaded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            processed_at      TIMESTAMPTZ,
            -- Indexing state, separate from the extraction one: a report can be
            -- extracted (READY) and not indexed yet. The chat requires both.
            index_status      TEXT,
            index_error       TEXT,
            indexed_at        TIMESTAMPTZ,
            fragment_count    INT,
            CONSTRAINT uk_reports_flight UNIQUE (flight_id),
            CONSTRAINT ck_reports_status CHECK (status IN ('PENDING', 'PROCESSING', 'READY', 'FAILED')),
            CONSTRAINT ck_reports_error CHECK (status <> 'FAILED' OR error_code IS NOT NULL),
            CONSTRAINT ck_reports_index_status CHECK (
                index_status IS NULL OR index_status IN ('PENDING', 'INDEXING', 'READY', 'FAILED'))
        )""")
    op.execute("CREATE INDEX ix_reports_project ON rag.reports (project_id)")
    op.execute("COMMENT ON COLUMN rag.reports.file_path IS "
               "'Path of the PDF relative to APP_REPORTS_DIRECTORY: {project_id}/{file}.pdf'")

    op.execute("""
        CREATE TABLE rag.summary_facts (
            id              BIGSERIAL PRIMARY KEY,
            report_id       BIGINT NOT NULL REFERENCES rag.reports (id) ON DELETE CASCADE,
            flight_id       BIGINT NOT NULL REFERENCES public.flights (id) ON DELETE CASCADE,
            project_id      BIGINT NOT NULL REFERENCES public.projects (id) ON DELETE CASCADE,
            fact_key        TEXT NOT NULL,
            fact_value      TEXT,
            numeric_value   NUMERIC,
            unit            TEXT,
            -- 0 = «it was in the report and could not be read», which is not «it was not there».
            confidence      REAL NOT NULL DEFAULT 1.0,
            raw_source_text TEXT,
            CONSTRAINT uk_summary_facts UNIQUE (report_id, fact_key),
            CONSTRAINT ck_summary_facts_confidence CHECK (confidence BETWEEN 0.0 AND 1.0),
            CONSTRAINT ck_summary_facts_no_value_without_confidence
                CHECK (confidence > 0.0 OR (numeric_value IS NULL AND fact_value IS NULL))
        )""")
    op.execute("CREATE INDEX ix_summary_facts_flight ON rag.summary_facts (flight_id, fact_key)")

    op.execute("""
        CREATE TABLE rag.image_results (
            id            BIGSERIAL PRIMARY KEY,
            report_id     BIGINT NOT NULL REFERENCES rag.reports (id) ON DELETE CASCADE,
            flight_id     BIGINT NOT NULL REFERENCES public.flights (id) ON DELETE CASCADE,
            project_id    BIGINT NOT NULL REFERENCES public.projects (id) ON DELETE CASCADE,
            -- The «ID» column of the PDF as is; not derived from the file name.
            image_index   INT NOT NULL,
            filename      TEXT NOT NULL,
            is_selected   BOOLEAN,
            status        TEXT NOT NULL,
            -- NULL, never 0, when the image was not processed.
            coverage_pct  NUMERIC(6, 2),
            area_m2       NUMERIC(12, 2),
            tree_count    INT,
            -- The coordinate IS stored for the failed ones: it shows where the
            -- processing gaps were on the ground.
            geom          geometry(Point, 4326),
            CONSTRAINT uk_image_results UNIQUE (report_id, image_index),
            CONSTRAINT ck_image_results_status CHECK (status IN ('OK', 'FAILED', 'PENDING')),
            CONSTRAINT ck_image_results_no_measures_unless_ok CHECK (
                status = 'OK'
                OR (coverage_pct IS NULL AND area_m2 IS NULL AND tree_count IS NULL)),
            CONSTRAINT ck_image_results_ranges CHECK (
                (coverage_pct IS NULL OR coverage_pct BETWEEN 0 AND 100)
                AND (area_m2 IS NULL OR area_m2 >= 0)
                AND (tree_count IS NULL OR tree_count >= 0))
        )""")
    op.execute("CREATE INDEX ix_image_results_report ON rag.image_results (report_id)")
    op.execute("CREATE INDEX ix_image_results_flight ON rag.image_results (flight_id)")
    op.execute("CREATE INDEX ix_image_results_geom ON rag.image_results USING GIST (geom)")

    op.execute("""
        CREATE TABLE rag.report_assets (
            id          BIGSERIAL PRIMARY KEY,
            report_id   BIGINT NOT NULL REFERENCES rag.reports (id) ON DELETE CASCADE,
            asset_type  TEXT NOT NULL,
            filename    TEXT NOT NULL,
            CONSTRAINT uk_report_assets UNIQUE (report_id, asset_type),
            CONSTRAINT ck_report_assets_type CHECK (
                asset_type IN ('heatmap_visual', 'coverage_raster', 'kml', 'kmz'))
        )""")
    op.execute("CREATE INDEX ix_report_assets_report ON rag.report_assets (report_id)")

    # ------------------------------------------------------------------------
    #  rag schema: semantic index
    # ------------------------------------------------------------------------
    op.execute(f"""
        CREATE TABLE rag.fragments (
            id           BIGSERIAL PRIMARY KEY,
            report_id    BIGINT NOT NULL REFERENCES rag.reports (id) ON DELETE CASCADE,
            flight_id    BIGINT NOT NULL REFERENCES public.flights (id) ON DELETE CASCADE,
            project_id   BIGINT NOT NULL REFERENCES public.projects (id) ON DELETE CASCADE,
            kind         TEXT NOT NULL,
            position     INT NOT NULL,
            page         INT,
            image_index  INT,
            content      TEXT NOT NULL,
            metadata     JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            embedding    vector({dimension}) NOT NULL,
            CONSTRAINT uk_fragments_position UNIQUE (report_id, position),
            CONSTRAINT ck_fragments_kind CHECK (
                kind IN ('FLIGHT', 'SUMMARY', 'PAGE', 'IMAGE', 'FILES')),
            CONSTRAINT ck_fragments_content CHECK (length(content) > 0)
        )""")
    op.execute("CREATE INDEX ix_fragments_report ON rag.fragments (report_id)")
    op.execute("CREATE INDEX ix_fragments_flight ON rag.fragments (flight_id)")
    # Cosine distance: the one text embedding models use.
    op.execute("CREATE INDEX ix_fragments_embedding ON rag.fragments "
               "USING hnsw (embedding vector_cosine_ops)")

    # ------------------------------------------------------------------------
    #  rag schema: chat
    # ------------------------------------------------------------------------
    op.execute("""
        CREATE TABLE rag.chat_sessions (
            id          BIGSERIAL PRIMARY KEY,
            project_id  BIGINT NOT NULL REFERENCES public.projects (id) ON DELETE CASCADE,
            flight_id   BIGINT REFERENCES public.flights (id) ON DELETE CASCADE,
            -- There is no authentication today and it arrives as 'anonymous';
            -- removing it would force a data migration the day login exists.
            user_id     TEXT NOT NULL DEFAULT 'anonymous',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX ix_chat_sessions_flight ON rag.chat_sessions (flight_id)")

    op.execute("""
        CREATE TABLE rag.chat_messages (
            id            BIGSERIAL PRIMARY KEY,
            session_id    BIGINT NOT NULL REFERENCES rag.chat_sessions (id) ON DELETE CASCADE,
            role          TEXT NOT NULL,
            content       TEXT NOT NULL,
            source_type   TEXT,
            latency_ms    INT,
            sources       JSONB,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_chat_messages_role CHECK (role IN ('user', 'assistant')),
            CONSTRAINT ck_chat_messages_source CHECK (
                source_type IS NULL OR source_type IN ('SEMANTIC', 'NO_CONTEXT'))
        )""")
    op.execute("CREATE INDEX ix_chat_messages_session ON rag.chat_messages (session_id, id)")


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS rag CASCADE")
    for table in ("upload_bands", "uploads", "flights", "projects", "plots", "raster_layer_bands",
                  "raster_layers"):
        op.execute(f"DROP TABLE IF EXISTS public.{table} CASCADE")
