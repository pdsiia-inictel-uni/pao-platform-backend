"""Initial schema."""

from __future__ import annotations

from alembic import op

from geoportal.shared.infrastructure.configuration import settings

revision = "001"
down_revision = None
branch_labels = None
depends_on = None

SLUG = "'^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$'"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE SCHEMA rag")
    _users()
    _projects()
    _vector_layers()
    _reports()
    _chat(settings().app_rag_dimension)


def _users() -> None:
    op.execute("""
        CREATE TABLE users (
            id                    UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
            first_names           VARCHAR(100) NOT NULL,
            last_names            VARCHAR(100) NOT NULL,
            email                 VARCHAR(254) NOT NULL,
            password_hash         TEXT         NOT NULL,
            role                  VARCHAR(10)  NOT NULL,
            must_change_password  BOOLEAN      NOT NULL DEFAULT TRUE,
            CONSTRAINT ck_users_role CHECK (role IN ('ADMIN', 'PUBLISHER')),
            CONSTRAINT ck_users_email CHECK (email = lower(email) AND email LIKE '%_@_%'),
            CONSTRAINT ck_users_names CHECK (length(btrim(first_names)) > 0
                                             AND length(btrim(last_names)) > 0)
        )""")
    op.execute("CREATE UNIQUE INDEX uk_users_email ON users (email)")
    op.execute("CREATE UNIQUE INDEX uk_users_single_admin ON users (role) WHERE role = 'ADMIN'")
    # The only administrator cannot be deleted or demoted.
    op.execute("""
        CREATE FUNCTION protect_admin() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND OLD.role = 'ADMIN' THEN
                RAISE EXCEPTION 'the administrator cannot be deleted';
            END IF;
            IF TG_OP = 'UPDATE' AND OLD.role IS DISTINCT FROM NEW.role THEN
                RAISE EXCEPTION 'the role of a user cannot change';
            END IF;
            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END $$""")
    op.execute("CREATE TRIGGER tg_users_protect_admin BEFORE DELETE OR UPDATE OF role ON users "
               "FOR EACH ROW EXECUTE FUNCTION protect_admin()")
    op.execute("""
        CREATE TABLE user_sessions (
            token_hash  CHAR(64)    PRIMARY KEY,
            user_id     UUID        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at  TIMESTAMPTZ NOT NULL
        )""")
    op.execute("CREATE INDEX ix_user_sessions_user ON user_sessions (user_id)")
    op.execute("CREATE INDEX ix_user_sessions_expiry ON user_sessions (expires_at)")


def _projects() -> None:
    op.execute(f"""
        CREATE TABLE projects (
            id            BIGSERIAL    PRIMARY KEY,
            slug          VARCHAR(64)  NOT NULL,
            name          VARCHAR(255) NOT NULL,
            description   TEXT,
            created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
            owner_id      UUID         REFERENCES users (id) ON DELETE RESTRICT,
            status        VARCHAR(10)  NOT NULL DEFAULT 'DRAFT',
            published_at  TIMESTAMPTZ,
            CONSTRAINT uk_projects_slug UNIQUE (slug),
            CONSTRAINT ck_projects_slug CHECK (slug ~ {SLUG}),
            CONSTRAINT ck_projects_slug_not_reserved CHECK (slug NOT LIKE 'upload-%'),
            CONSTRAINT ck_projects_status CHECK (status IN ('DRAFT', 'PUBLISHED')),
            CONSTRAINT ck_projects_published CHECK (
                (status = 'PUBLISHED') = (published_at IS NOT NULL))
        )""")
    op.execute("CREATE INDEX ix_projects_owner ON projects (owner_id)")
    op.execute("""
        CREATE TABLE flights (
            id             BIGSERIAL   PRIMARY KEY,
            project_id     BIGINT      NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            code           VARCHAR(64) NOT NULL,
            zone           VARCHAR(16),
            version        VARCHAR(16),
            captured_on    DATE,
            source_folder  VARCHAR(255),
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uk_flights_code UNIQUE (project_id, code),
            CONSTRAINT ck_flights_code CHECK (code ~ '^[a-z0-9][a-z0-9._-]{0,62}[a-z0-9]$')
        )""")
    op.execute("CREATE INDEX ix_flights_project ON flights (project_id)")
    op.execute("CREATE INDEX ix_flights_date ON flights (project_id, captured_on DESC)")


def _vector_layers() -> None:
    op.execute(f"""
        CREATE TABLE vector_layers (
            id             BIGSERIAL        PRIMARY KEY,
            slug           VARCHAR(64)      NOT NULL,
            project_id     BIGINT           NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            title          VARCHAR(255)     NOT NULL,
            feature_count  INT              NOT NULL,
            point_count    INT              NOT NULL DEFAULT 0,
            line_count     INT              NOT NULL DEFAULT 0,
            polygon_count  INT              NOT NULL DEFAULT 0,
            min_lon        DOUBLE PRECISION NOT NULL,
            min_lat        DOUBLE PRECISION NOT NULL,
            max_lon        DOUBLE PRECISION NOT NULL,
            max_lat        DOUBLE PRECISION NOT NULL,
            file_sha256    VARCHAR(64)      NOT NULL,
            size_bytes     BIGINT           NOT NULL,
            source_ip      VARCHAR(45),
            created_at     TIMESTAMPTZ      NOT NULL DEFAULT now(),
            CONSTRAINT uk_vector_layers_slug UNIQUE (slug),
            CONSTRAINT ck_vector_layers_slug CHECK (slug ~ {SLUG}),
            CONSTRAINT ck_vector_layers_prefix CHECK (slug LIKE 'vector-%'),
            CONSTRAINT ck_vector_layers_size CHECK (size_bytes > 0),
            CONSTRAINT ck_vector_layers_counts CHECK (
                feature_count > 0 AND point_count >= 0 AND line_count >= 0 AND polygon_count >= 0),
            CONSTRAINT ck_vector_layers_bounds CHECK (
                min_lon BETWEEN -180 AND 180 AND max_lon BETWEEN -180 AND 180
                AND min_lat BETWEEN -90 AND 90 AND max_lat BETWEEN -90 AND 90
                AND min_lon <= max_lon AND min_lat <= max_lat)
        )""")
    # One KML layer per project.
    op.execute("CREATE UNIQUE INDEX uk_vector_layers_project ON vector_layers (project_id)")
    op.execute("CREATE INDEX ix_vector_layers_project ON vector_layers (project_id, created_at DESC)")
    op.execute("CREATE INDEX ix_vector_layers_source ON vector_layers (source_ip)")
    op.execute("""
        CREATE TABLE vector_features (
            id               BIGSERIAL PRIMARY KEY,
            vector_layer_id  BIGINT    NOT NULL REFERENCES vector_layers (id) ON DELETE CASCADE,
            position         INT       NOT NULL,
            name             VARCHAR(255),
            description      TEXT,
            attributes       JSONB     NOT NULL DEFAULT '{}'::jsonb,
            geom             geometry(Geometry, 4326) NOT NULL,
            CONSTRAINT uk_vector_features_position UNIQUE (vector_layer_id, position),
            CONSTRAINT ck_vector_features_position CHECK (position >= 0),
            CONSTRAINT ck_vector_features_attributes CHECK (jsonb_typeof(attributes) = 'object'),
            CONSTRAINT ck_vector_features_geom CHECK (NOT ST_IsEmpty(geom) AND ST_NDims(geom) = 2)
        )""")
    op.execute("CREATE INDEX ix_vector_features_geom ON vector_features USING GIST (geom)")


def _reports() -> None:
    op.execute("""
        CREATE TABLE rag.reports (
            id              BIGSERIAL   PRIMARY KEY,
            external_id     UUID        NOT NULL UNIQUE,
            flight_id       BIGINT      NOT NULL REFERENCES flights (id) ON DELETE CASCADE,
            project_id      BIGINT      NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            filename        TEXT        NOT NULL,
            content_hash    CHAR(64)    NOT NULL,
            format_version  TEXT        NOT NULL,
            generated_at    TIMESTAMPTZ NOT NULL,
            raw_text        TEXT        NOT NULL,
            uploaded_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            index_status    TEXT        NOT NULL,
            index_error     TEXT,
            indexed_at      TIMESTAMPTZ,
            fragment_count  INT,
            CONSTRAINT uk_reports_flight UNIQUE (flight_id),
            CONSTRAINT ck_reports_index_status CHECK (
                index_status IN ('PENDING', 'INDEXING', 'READY', 'FAILED'))
        )""")
    # One report per project.
    op.execute("CREATE UNIQUE INDEX uk_reports_project ON rag.reports (project_id)")
    op.execute("""
        CREATE TABLE rag.summary_facts (
            id             BIGSERIAL PRIMARY KEY,
            report_id      BIGINT    NOT NULL REFERENCES rag.reports (id) ON DELETE CASCADE,
            flight_id      BIGINT    NOT NULL REFERENCES flights (id) ON DELETE CASCADE,
            project_id     BIGINT    NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            fact_key       TEXT      NOT NULL,
            fact_value     TEXT      NOT NULL,
            numeric_value  NUMERIC,
            unit           TEXT,
            CONSTRAINT uk_summary_facts UNIQUE (report_id, fact_key)
        )""")
    op.execute("CREATE INDEX ix_summary_facts_flight ON rag.summary_facts (flight_id, fact_key)")
    op.execute("""
        CREATE TABLE rag.image_results (
            id           BIGSERIAL PRIMARY KEY,
            report_id    BIGINT    NOT NULL REFERENCES rag.reports (id) ON DELETE CASCADE,
            flight_id    BIGINT    NOT NULL REFERENCES flights (id) ON DELETE CASCADE,
            project_id   BIGINT    NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            image_index  INT       NOT NULL,
            filename     TEXT      NOT NULL,
            palms        INT       NOT NULL,
            geom         geometry(Point, 4326) NOT NULL,
            CONSTRAINT uk_image_results UNIQUE (report_id, image_index),
            CONSTRAINT ck_image_results_palms CHECK (palms >= 0)
        )""")
    op.execute("CREATE INDEX ix_image_results_report ON rag.image_results (report_id)")
    op.execute("CREATE INDEX ix_image_results_flight ON rag.image_results (flight_id)")
    op.execute("CREATE INDEX ix_image_results_geom ON rag.image_results USING GIST (geom)")


def _chat(dimension: int) -> None:
    op.execute(f"""
        CREATE TABLE rag.fragments (
            id           BIGSERIAL PRIMARY KEY,
            report_id    BIGINT    NOT NULL REFERENCES rag.reports (id) ON DELETE CASCADE,
            flight_id    BIGINT    NOT NULL REFERENCES flights (id) ON DELETE CASCADE,
            project_id   BIGINT    NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            kind         TEXT      NOT NULL,
            position     INT       NOT NULL,
            image_index  INT,
            content      TEXT      NOT NULL,
            metadata     JSONB     NOT NULL DEFAULT '{{}}'::jsonb,
            embedding    vector({int(dimension)}) NOT NULL,
            CONSTRAINT uk_fragments_position UNIQUE (report_id, position),
            CONSTRAINT ck_fragments_content CHECK (length(content) > 0),
            CONSTRAINT ck_fragments_kind CHECK (
                kind IN ('FLIGHT', 'PHOTOS', 'INVENTORY', 'METHOD', 'IMAGE'))
        )""")
    op.execute("CREATE INDEX ix_fragments_report ON rag.fragments (report_id)")
    op.execute("CREATE INDEX ix_fragments_flight ON rag.fragments (flight_id)")
    op.execute("CREATE INDEX ix_fragments_embedding ON rag.fragments "
               "USING hnsw (embedding vector_cosine_ops)")
    op.execute("""
        CREATE TABLE rag.chat_sessions (
            id          BIGSERIAL   PRIMARY KEY,
            project_id  BIGINT      NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            flight_id   BIGINT      REFERENCES flights (id) ON DELETE CASCADE,
            user_id     TEXT        NOT NULL DEFAULT 'anonymous',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX ix_chat_sessions_flight ON rag.chat_sessions (flight_id)")
    op.execute("""
        CREATE TABLE rag.chat_messages (
            id           BIGSERIAL   PRIMARY KEY,
            session_id   BIGINT      NOT NULL REFERENCES rag.chat_sessions (id) ON DELETE CASCADE,
            role         TEXT        NOT NULL,
            content      TEXT        NOT NULL,
            source_type  TEXT,
            latency_ms   INT,
            sources      JSONB,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_chat_messages_role CHECK (role IN ('user', 'assistant')),
            CONSTRAINT ck_chat_messages_source CHECK (source_type IN ('SEMANTIC', 'NO_CONTEXT'))
        )""")
    op.execute("CREATE INDEX ix_chat_messages_session ON rag.chat_messages (session_id, id)")


def downgrade() -> None:
    op.execute("DROP SCHEMA rag CASCADE")
    op.execute("DROP TABLE vector_features, vector_layers, flights, projects, user_sessions, users")
    op.execute("DROP FUNCTION protect_admin()")
