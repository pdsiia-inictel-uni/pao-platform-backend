"""Raster uploads (GeoTIFF / KMZ) are withdrawn: only KML and PDF remain."""

from __future__ import annotations

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

SLUG = r"'^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$'"


def upgrade() -> None:
    # Dropping rows would leave their layers orphaned in GeoServer: stop instead.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM uploads) THEN
                RAISE EXCEPTION 'uploads still has raster layers: withdraw them first';
            END IF;
        END $$""")
    op.execute("DROP TABLE upload_bands")
    op.execute("DROP TABLE uploads")


def downgrade() -> None:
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
