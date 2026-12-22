"""Flight reports arrive as JSON and are registered complete.

There are no files, pages or extraction states any more. The reports already registered keep
their figures, their measurements, their index and their chat."""

from __future__ import annotations

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # One that was not read complete has nothing to chat about: it gives its place to another.
    op.execute("UPDATE rag.reports SET index_status = 'FAILED' "
               "WHERE status <> 'READY' OR index_status IS NULL")
    op.execute("ALTER TABLE rag.reports ALTER COLUMN index_status SET NOT NULL, "
               "DROP COLUMN file_path, DROP COLUMN page_count, DROP COLUMN status, "
               "DROP COLUMN error_code, DROP COLUMN error_message, DROP COLUMN warnings, "
               "DROP COLUMN processed_at")
    # A photo without measurements has no palm count: its state adds nothing.
    op.execute("ALTER TABLE rag.image_results DROP COLUMN status")
    op.execute("ALTER TABLE rag.fragments DROP COLUMN page")
    op.execute("DROP TABLE rag.report_assets")


def downgrade() -> None:
    op.execute("""
        ALTER TABLE rag.reports
            ALTER COLUMN index_status DROP NOT NULL,
            ADD COLUMN file_path     TEXT NOT NULL DEFAULT '',
            ADD COLUMN page_count    INT,
            ADD COLUMN status        TEXT NOT NULL DEFAULT 'READY',
            ADD COLUMN error_code    TEXT,
            ADD COLUMN error_message TEXT,
            ADD COLUMN warnings      JSONB NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN processed_at  TIMESTAMPTZ,
            ADD CONSTRAINT ck_reports_status
                CHECK (status IN ('PENDING', 'PROCESSING', 'READY', 'FAILED')),
            ADD CONSTRAINT ck_reports_error CHECK (status <> 'FAILED' OR error_code IS NOT NULL)
        """)
    op.execute("ALTER TABLE rag.reports ALTER COLUMN file_path DROP DEFAULT, "
               "ALTER COLUMN status SET DEFAULT 'PENDING'")
    op.execute("ALTER TABLE rag.image_results ADD COLUMN status TEXT NOT NULL DEFAULT 'OK'")
    op.execute("UPDATE rag.image_results SET status = 'FAILED' WHERE tree_count IS NULL "
               "AND coverage_pct IS NULL AND area_m2 IS NULL")
    op.execute("""
        ALTER TABLE rag.image_results
            ALTER COLUMN status DROP DEFAULT,
            ADD CONSTRAINT ck_image_results_status CHECK (status IN ('OK', 'FAILED', 'PENDING')),
            ADD CONSTRAINT ck_image_results_no_measures_unless_ok CHECK (
                status = 'OK'
                OR (coverage_pct IS NULL AND area_m2 IS NULL AND tree_count IS NULL))
        """)
    op.execute("ALTER TABLE rag.fragments ADD COLUMN page INT")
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
