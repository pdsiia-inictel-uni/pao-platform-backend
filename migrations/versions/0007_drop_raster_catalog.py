"""The orthophoto catalog served by GeoServer is withdrawn: only KML layers remain."""

from __future__ import annotations

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

SLUG = r"'^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$'"


def upgrade() -> None:
    # A registered orthophoto is data somebody loaded by hand: stop instead of losing it.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM raster_layers) THEN
                RAISE EXCEPTION 'raster_layers still has orthophotos: withdraw them first';
            END IF;
        END $$""")
    op.execute("DROP TABLE plots")
    op.execute("DROP TABLE raster_layer_bands")
    op.execute("DROP TABLE raster_layers")


def downgrade() -> None:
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
            area_ha          NUMERIC(14, 4)
                GENERATED ALWAYS AS (ST_Area(geom::geography) / 10000.0) STORED,
            CONSTRAINT uk_plots_code UNIQUE (raster_layer_id, code)
        )""")
    op.execute("CREATE INDEX ix_plots_layer ON plots (raster_layer_id)")
    op.execute("CREATE INDEX ix_plots_geom ON plots USING GIST (geom)")
