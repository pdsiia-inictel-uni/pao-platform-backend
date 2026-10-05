"""Esquema inicial: catálogo, proyectos, vuelos, cargas y esquema `rag`.

Revision ID: 0001
Revises:
Create Date: 2026-10-05

Consolida el estado FINAL del sistema Java en una sola migración, porque la
base de datos es nueva y no hay historial que preservar:

  · public: Flyway V1 a V6 (catálogo curado, cargas sin caducidad ni token de
    borrado, proyecto y vuelo, la capa pertenece al proyecto y declara su tipo).
  · rag:    Alembic 0001 del servicio de reportes (reporte, hechos, resultados
    por imagen, archivos declarados y chat).

Las restricciones CHECK se conservan todas: son las invariantes del dominio
sostenidas también por el motor (NULL no es 0, sin confianza no hay valor, el
slug no puede alterar una URL…). Si un cambio futuro del código las violara, el
INSERT fallaría en vez de corromper los datos en silencio.
"""

from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SLUG = r"'^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$'"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    # ------------------------------------------------------------------------
    #  Catálogo curado (V1)
    # ------------------------------------------------------------------------
    op.execute(f"""
        CREATE TABLE capa_raster (
            id              BIGSERIAL     PRIMARY KEY,
            slug            VARCHAR(64)   NOT NULL,
            workspace       VARCHAR(64)   NOT NULL,
            nombre_capa     VARCHAR(64)   NOT NULL,
            titulo          VARCHAR(255)  NOT NULL,
            descripcion     TEXT,
            srid_nativo     INTEGER       NOT NULL,
            extension_4326  geometry(Polygon, 4326) NOT NULL,
            gsd_cm          NUMERIC(10, 2),
            fecha_captura   DATE,
            sensor          VARCHAR(128),
            -- Nace en FALSE: una capa recién cargada no se publica sola.
            publicada       BOOLEAN       NOT NULL DEFAULT FALSE,
            creado_en       TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
            CONSTRAINT uk_capa_raster_slug   UNIQUE (slug),
            CONSTRAINT uk_capa_raster_nombre UNIQUE (workspace, nombre_capa),
            CONSTRAINT ck_capa_raster_slug CHECK (slug ~ {SLUG}),
            CONSTRAINT ck_capa_raster_slug_no_reservado CHECK (slug NOT LIKE 'carga-%'),
            CONSTRAINT ck_capa_raster_srid CHECK (srid_nativo > 0),
            CONSTRAINT ck_capa_raster_gsd  CHECK (gsd_cm IS NULL OR gsd_cm > 0)
        )""")
    op.execute("CREATE INDEX ix_capa_raster_extension ON capa_raster USING GIST (extension_4326)")
    op.execute("CREATE INDEX ix_capa_raster_publicada ON capa_raster (fecha_captura DESC, id DESC) "
               "WHERE publicada")

    op.execute("""
        CREATE TABLE banda_capa (
            id              BIGSERIAL    PRIMARY KEY,
            capa_raster_id  BIGINT       NOT NULL REFERENCES capa_raster (id) ON DELETE CASCADE,
            nombre          VARCHAR(32)  NOT NULL,
            indice          SMALLINT     NOT NULL,
            CONSTRAINT uk_banda_capa UNIQUE (capa_raster_id, nombre),
            CONSTRAINT ck_banda_capa_indice CHECK (indice >= 0)
        )""")
    op.execute("CREATE INDEX ix_banda_capa_capa ON banda_capa (capa_raster_id)")

    op.execute("""
        CREATE TABLE parcela (
            id              BIGSERIAL    PRIMARY KEY,
            capa_raster_id  BIGINT       NOT NULL REFERENCES capa_raster (id) ON DELETE CASCADE,
            codigo          VARCHAR(64)  NOT NULL,
            nombre          VARCHAR(255),
            geom            geometry(Polygon, 4326) NOT NULL,
            -- Derivada del polígono: no puede quedar una cifra que lo contradiga.
            superficie_ha   NUMERIC(14, 4)
                GENERATED ALWAYS AS (ST_Area(geom::geography) / 10000.0) STORED,
            CONSTRAINT uk_parcela_codigo UNIQUE (capa_raster_id, codigo)
        )""")
    op.execute("CREATE INDEX ix_parcela_capa ON parcela (capa_raster_id)")
    op.execute("CREATE INDEX ix_parcela_geom ON parcela USING GIST (geom)")

    # ------------------------------------------------------------------------
    #  Proyecto y vuelo (V4)
    # ------------------------------------------------------------------------
    op.execute(f"""
        CREATE TABLE proyecto (
            id           BIGSERIAL     PRIMARY KEY,
            slug         VARCHAR(64)   NOT NULL,
            nombre       VARCHAR(255)  NOT NULL,
            descripcion  TEXT,
            creado_en    TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
            CONSTRAINT uk_proyecto_slug UNIQUE (slug),
            CONSTRAINT ck_proyecto_slug CHECK (slug ~ {SLUG}),
            CONSTRAINT ck_proyecto_slug_no_reservado CHECK (slug NOT LIKE 'carga-%')
        )""")

    op.execute("""
        CREATE TABLE vuelo (
            id              BIGSERIAL     PRIMARY KEY,
            proyecto_id     BIGINT        NOT NULL REFERENCES proyecto (id) ON DELETE CASCADE,
            -- Extraído de la carpeta de imágenes que declara el PDF; no se inventa.
            codigo          VARCHAR(64)   NOT NULL,
            zona            VARCHAR(16),
            version         VARCHAR(16),
            fecha_captura   DATE,
            carpeta_origen  VARCHAR(255),
            creado_en       TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
            CONSTRAINT uk_vuelo_codigo UNIQUE (proyecto_id, codigo),
            CONSTRAINT ck_vuelo_codigo CHECK (codigo ~ '^[a-z0-9][a-z0-9._-]{0,62}[a-z0-9]$')
        )""")
    op.execute("CREATE INDEX ix_vuelo_proyecto ON vuelo (proyecto_id)")
    op.execute("CREATE INDEX ix_vuelo_fecha ON vuelo (proyecto_id, fecha_captura DESC)")

    # ------------------------------------------------------------------------
    #  Capas subidas (V2, V3, V5, V6)
    # ------------------------------------------------------------------------
    op.execute(f"""
        CREATE TABLE carga (
            id              BIGSERIAL     PRIMARY KEY,
            -- URL-capacidad: «carga-» + 26 caracteres aleatorios.
            slug            VARCHAR(64)   NOT NULL,
            workspace       VARCHAR(64)   NOT NULL,
            nombre_capa     VARCHAR(64)   NOT NULL,
            -- Solo presentación, derivado y saneado del nombre original.
            titulo          VARCHAR(255)  NOT NULL,
            srid_nativo     INTEGER       NOT NULL,
            extension_4326  geometry(Polygon, 4326) NOT NULL,
            gsd_cm          NUMERIC(10, 2),
            archivo_sha256  VARCHAR(64)   NOT NULL,
            tamano_bytes    BIGINT        NOT NULL,
            ip_origen       VARCHAR(45),
            creado_en       TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
            -- ON DELETE SET NULL: borrar la fila del vuelo o del proyecto no
            -- puede llevarse por delante una capa que sigue publicada en
            -- GeoServer; la retirada ordenada la hace el caso de uso.
            vuelo_id        BIGINT REFERENCES vuelo (id) ON DELETE SET NULL,
            proyecto_id     BIGINT REFERENCES proyecto (id) ON DELETE SET NULL,
            tipo_producto   VARCHAR(32)   NOT NULL DEFAULT 'ORTOMOSAICO',
            tipo_dato       VARCHAR(16),
            CONSTRAINT uk_carga_slug    UNIQUE (slug),
            CONSTRAINT uk_carga_nombre  UNIQUE (workspace, nombre_capa),
            CONSTRAINT ck_carga_slug    CHECK (slug ~ {SLUG}),
            CONSTRAINT ck_carga_prefijo CHECK (slug LIKE 'carga-%'),
            CONSTRAINT ck_carga_srid    CHECK (srid_nativo > 0),
            CONSTRAINT ck_carga_gsd     CHECK (gsd_cm IS NULL OR gsd_cm > 0),
            CONSTRAINT ck_carga_tamano  CHECK (tamano_bytes > 0),
            CONSTRAINT ck_carga_tipo_producto CHECK (tipo_producto IN
                ('ORTOMOSAICO', 'INDICE_VEGETACION', 'MAPA_CALOR', 'IMAGEN_SATELITAL'))
        )""")
    op.execute("CREATE INDEX ix_carga_extension ON carga USING GIST (extension_4326)")
    op.execute("CREATE INDEX ix_carga_origen ON carga (ip_origen)")
    op.execute("CREATE INDEX ix_carga_vuelo ON carga (vuelo_id) WHERE vuelo_id IS NOT NULL")
    op.execute("CREATE INDEX ix_carga_proyecto ON carga (proyecto_id) WHERE proyecto_id IS NOT NULL")

    op.execute("""
        CREATE TABLE banda_carga (
            id        BIGSERIAL    PRIMARY KEY,
            carga_id  BIGINT       NOT NULL REFERENCES carga (id) ON DELETE CASCADE,
            nombre    VARCHAR(32)  NOT NULL,
            indice    SMALLINT     NOT NULL,
            CONSTRAINT uk_banda_carga UNIQUE (carga_id, nombre),
            CONSTRAINT ck_banda_carga_indice CHECK (indice >= 0)
        )""")
    op.execute("CREATE INDEX ix_banda_carga ON banda_carga (carga_id)")

    # ------------------------------------------------------------------------
    #  Esquema rag: el reporte extraído
    # ------------------------------------------------------------------------
    op.execute("CREATE SCHEMA IF NOT EXISTS rag")

    op.execute("""
        CREATE TABLE rag.report (
            id                BIGSERIAL PRIMARY KEY,
            external_id       UUID NOT NULL UNIQUE,
            flight_id         BIGINT NOT NULL REFERENCES public.vuelo(id) ON DELETE CASCADE,
            project_id        BIGINT NOT NULL REFERENCES public.proyecto(id) ON DELETE CASCADE,
            file_path         TEXT NOT NULL,
            filename          TEXT NOT NULL,
            content_hash      CHAR(64) NOT NULL,
            template_version  TEXT,
            generated_at      TIMESTAMPTZ,
            status            TEXT NOT NULL DEFAULT 'PENDING',
            error_code        TEXT,
            error_message     TEXT,
            -- Texto crudo completo: permite reprocesar sin volver a pedir el archivo.
            raw_text          TEXT,
            warnings          JSONB NOT NULL DEFAULT '[]'::jsonb,
            page_count        INT,
            uploaded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            processed_at      TIMESTAMPTZ,
            CONSTRAINT one_report_per_flight UNIQUE (flight_id),
            CONSTRAINT ck_report_status CHECK (status IN ('PENDING', 'PROCESSING', 'READY', 'FAILED')),
            CONSTRAINT ck_report_error CHECK (status <> 'FAILED' OR error_code IS NOT NULL)
        )""")
    op.execute("CREATE INDEX idx_report_project ON rag.report (project_id)")

    op.execute("""
        CREATE TABLE rag.summary_fact (
            id              BIGSERIAL PRIMARY KEY,
            report_id       BIGINT NOT NULL REFERENCES rag.report(id) ON DELETE CASCADE,
            flight_id       BIGINT NOT NULL REFERENCES public.vuelo(id) ON DELETE CASCADE,
            project_id      BIGINT NOT NULL REFERENCES public.proyecto(id) ON DELETE CASCADE,
            fact_key        TEXT NOT NULL,
            fact_value      TEXT,
            numeric_value   NUMERIC,
            unit            TEXT,
            -- 0 = «estaba en el reporte y no se pudo leer», que no es «no estaba».
            confidence      REAL NOT NULL DEFAULT 1.0,
            raw_source_text TEXT,
            CONSTRAINT uk_summary_fact UNIQUE (report_id, fact_key),
            CONSTRAINT ck_summary_confidence CHECK (confidence BETWEEN 0.0 AND 1.0),
            CONSTRAINT ck_summary_sin_valor_sin_confianza
                CHECK (confidence > 0.0 OR (numeric_value IS NULL AND fact_value IS NULL))
        )""")
    op.execute("CREATE INDEX idx_summary_flight ON rag.summary_fact (flight_id, fact_key)")

    op.execute("""
        CREATE TABLE rag.image_result (
            id              BIGSERIAL PRIMARY KEY,
            report_id       BIGINT NOT NULL REFERENCES rag.report(id) ON DELETE CASCADE,
            flight_id       BIGINT NOT NULL REFERENCES public.vuelo(id) ON DELETE CASCADE,
            project_id      BIGINT NOT NULL REFERENCES public.proyecto(id) ON DELETE CASCADE,
            -- Columna «ID» del PDF tal cual; no se deriva del nombre de archivo.
            image_index     INT NOT NULL,
            filename        TEXT NOT NULL,
            usar            BOOLEAN,
            estado          TEXT NOT NULL,
            -- NULL, jamás 0, cuando la imagen no se procesó.
            cobertura_pct   NUMERIC(6,2),
            area_m2         NUMERIC(12,2),
            arboles_count   INT,
            -- La coordenada SÍ se guarda en las fallidas: muestra dónde quedaron
            -- los huecos de procesamiento sobre el terreno.
            geom            geometry(Point, 4326),
            CONSTRAINT uk_image_result UNIQUE (report_id, image_index),
            CONSTRAINT ck_image_estado CHECK (estado IN ('OK', 'FALLO', 'PENDIENTE')),
            CONSTRAINT ck_image_sin_medidas_si_no_ok CHECK (
                estado = 'OK'
                OR (cobertura_pct IS NULL AND area_m2 IS NULL AND arboles_count IS NULL)),
            CONSTRAINT ck_image_rangos CHECK (
                (cobertura_pct IS NULL OR cobertura_pct BETWEEN 0 AND 100)
                AND (area_m2 IS NULL OR area_m2 >= 0)
                AND (arboles_count IS NULL OR arboles_count >= 0))
        )""")
    op.execute("CREATE INDEX idx_image_report ON rag.image_result (report_id)")
    op.execute("CREATE INDEX idx_image_flight ON rag.image_result (flight_id)")
    op.execute("CREATE INDEX idx_image_geom ON rag.image_result USING GIST (geom)")

    op.execute("""
        CREATE TABLE rag.report_asset (
            id          BIGSERIAL PRIMARY KEY,
            report_id   BIGINT NOT NULL REFERENCES rag.report(id) ON DELETE CASCADE,
            asset_type  TEXT NOT NULL,
            filename    TEXT NOT NULL,
            CONSTRAINT uk_report_asset UNIQUE (report_id, asset_type),
            CONSTRAINT ck_asset_type CHECK (
                asset_type IN ('heatmap_visual', 'raster_cobertura', 'kml', 'kmz'))
        )""")
    op.execute("CREATE INDEX idx_asset_report ON rag.report_asset (report_id)")

    op.execute("""
        CREATE TABLE rag.chat_session (
            id          BIGSERIAL PRIMARY KEY,
            project_id  BIGINT NOT NULL REFERENCES public.proyecto(id) ON DELETE CASCADE,
            flight_id   BIGINT REFERENCES public.vuelo(id) ON DELETE CASCADE,
            -- Hoy no hay autenticación y llega como 'anonimo'; quitarlo obligaría a
            -- migrar datos el día que exista login.
            user_id     TEXT NOT NULL DEFAULT 'anonimo',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX idx_session_flight ON rag.chat_session (flight_id)")

    op.execute("""
        CREATE TABLE rag.chat_message (
            id            BIGSERIAL PRIMARY KEY,
            session_id    BIGINT NOT NULL REFERENCES rag.chat_session(id) ON DELETE CASCADE,
            role          TEXT NOT NULL,
            content       TEXT NOT NULL,
            intent        TEXT,
            intent_params JSONB,
            source_type   TEXT,
            latency_ms    INT,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_message_role CHECK (role IN ('user', 'assistant'))
        )""")
    op.execute("CREATE INDEX idx_message_session ON rag.chat_message (session_id, id)")


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS rag CASCADE")
    for tabla in ("banda_carga", "carga", "vuelo", "proyecto", "parcela", "banda_capa",
                  "capa_raster"):
        op.execute(f"DROP TABLE IF EXISTS public.{tabla} CASCADE")
