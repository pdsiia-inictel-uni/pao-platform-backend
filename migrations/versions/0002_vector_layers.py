"""Vector layers (KML): points, lines and polygons stored in PostGIS."""

from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SLUG = r"'^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$'"


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE vector_layers (
            id             BIGSERIAL     PRIMARY KEY,
            -- Capability URL: «vector-» + 26 random characters.
            slug           VARCHAR(64)   NOT NULL,
            project_id     BIGINT        NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            -- Presentation only, derived and sanitized from the original name.
            title          VARCHAR(255)  NOT NULL,
            feature_count  INTEGER       NOT NULL,
            point_count    INTEGER       NOT NULL DEFAULT 0,
            line_count     INTEGER       NOT NULL DEFAULT 0,
            polygon_count  INTEGER       NOT NULL DEFAULT 0,
            -- Envelope as four numbers and not as a polygon: a layer with a single
            -- point has no area and is still a valid layer.
            min_lon        DOUBLE PRECISION NOT NULL,
            min_lat        DOUBLE PRECISION NOT NULL,
            max_lon        DOUBLE PRECISION NOT NULL,
            max_lat        DOUBLE PRECISION NOT NULL,
            file_sha256    VARCHAR(64)   NOT NULL,
            size_bytes     BIGINT        NOT NULL,
            source_ip      VARCHAR(45),
            created_at     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
            CONSTRAINT uk_vector_layers_slug   UNIQUE (slug),
            CONSTRAINT ck_vector_layers_slug   CHECK (slug ~ {SLUG}),
            CONSTRAINT ck_vector_layers_prefix CHECK (slug LIKE 'vector-%'),
            CONSTRAINT ck_vector_layers_counts CHECK (
                feature_count > 0 AND point_count >= 0 AND line_count >= 0 AND polygon_count >= 0),
            CONSTRAINT ck_vector_layers_bounds CHECK (
                min_lon BETWEEN -180 AND 180 AND max_lon BETWEEN -180 AND 180
                AND min_lat BETWEEN -90 AND 90 AND max_lat BETWEEN -90 AND 90
                AND min_lon <= max_lon AND min_lat <= max_lat),
            CONSTRAINT ck_vector_layers_size   CHECK (size_bytes > 0)
        )""")
    op.execute("CREATE INDEX ix_vector_layers_project ON vector_layers (project_id, created_at DESC)")
    op.execute("CREATE INDEX ix_vector_layers_source ON vector_layers (source_ip)")

    op.execute("""
        CREATE TABLE vector_features (
            id               BIGSERIAL     PRIMARY KEY,
            vector_layer_id  BIGINT        NOT NULL REFERENCES vector_layers (id) ON DELETE CASCADE,
            position         INTEGER       NOT NULL,
            name             VARCHAR(255),
            description      TEXT,
            attributes       JSONB         NOT NULL DEFAULT '{}'::jsonb,
            geom             geometry(Geometry, 4326) NOT NULL,
            CONSTRAINT uk_vector_features_position UNIQUE (vector_layer_id, position),
            CONSTRAINT ck_vector_features_position CHECK (position >= 0),
            CONSTRAINT ck_vector_features_geom CHECK (NOT ST_IsEmpty(geom) AND ST_NDims(geom) = 2),
            CONSTRAINT ck_vector_features_attributes CHECK (jsonb_typeof(attributes) = 'object')
        )""")
    op.execute("CREATE INDEX ix_vector_features_geom ON vector_features USING GIST (geom)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.vector_features")
    op.execute("DROP TABLE IF EXISTS public.vector_layers")
