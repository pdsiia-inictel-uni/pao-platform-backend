"""The tables of the report follow the Telepalma JSON: what only the old reports had is dropped."""

from __future__ import annotations

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The old reports have figures nobody else has: stop instead of losing them.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM rag.reports
                        WHERE template_version IS DISTINCT FROM 'telepalma-2') THEN
                RAISE EXCEPTION 'there are reports of an old format: delete them and upload their datos_vuelo.json';
            END IF;
        END $$""")
    op.execute("ALTER TABLE rag.reports RENAME COLUMN template_version TO format_version")
    op.execute("ALTER TABLE rag.reports ALTER COLUMN format_version SET NOT NULL, "
               "ALTER COLUMN generated_at SET NOT NULL, ALTER COLUMN raw_text SET NOT NULL")
    op.execute("ALTER TABLE rag.image_results RENAME COLUMN tree_count TO palms")
    op.execute("ALTER TABLE rag.image_results DROP CONSTRAINT ck_image_results_ranges, "
               "DROP COLUMN is_selected, DROP COLUMN coverage_pct, DROP COLUMN area_m2, "
               "ALTER COLUMN palms SET NOT NULL, ALTER COLUMN geom SET NOT NULL, "
               "ADD CONSTRAINT ck_image_results_palms CHECK (palms >= 0)")
    op.execute("ALTER TABLE rag.summary_facts "
               "DROP CONSTRAINT ck_summary_facts_confidence, "
               "DROP CONSTRAINT ck_summary_facts_no_value_without_confidence, "
               "DROP COLUMN confidence, DROP COLUMN raw_source_text, "
               "ALTER COLUMN fact_value SET NOT NULL")
    # The chat keeps answering with the old fragments until scripts/reindex.py rewrites them.
    op.execute("ALTER TABLE rag.fragments DROP CONSTRAINT ck_fragments_kind")
    op.execute("""
        UPDATE rag.fragments SET kind = CASE metadata->>'section'
            WHEN 'processing' THEN 'PHOTOS' WHEN 'parameters' THEN 'METHOD' ELSE 'INVENTORY' END
         WHERE kind NOT IN ('FLIGHT', 'IMAGE')""")
    op.execute("ALTER TABLE rag.fragments ADD CONSTRAINT ck_fragments_kind CHECK "
               "(kind IN ('FLIGHT', 'PHOTOS', 'INVENTORY', 'METHOD', 'IMAGE'))")


def downgrade() -> None:
    op.execute("ALTER TABLE rag.fragments DROP CONSTRAINT ck_fragments_kind")
    op.execute("UPDATE rag.fragments SET kind = 'SUMMARY' "
               "WHERE kind IN ('PHOTOS', 'INVENTORY', 'METHOD')")
    op.execute("ALTER TABLE rag.fragments ADD CONSTRAINT ck_fragments_kind CHECK "
               "(kind IN ('FLIGHT', 'SUMMARY', 'PAGE', 'IMAGE', 'FILES'))")
    op.execute("""
        ALTER TABLE rag.summary_facts
            ALTER COLUMN fact_value DROP NOT NULL,
            ADD COLUMN confidence REAL NOT NULL DEFAULT 1.0,
            ADD COLUMN raw_source_text TEXT,
            ADD CONSTRAINT ck_summary_facts_confidence CHECK (confidence BETWEEN 0.0 AND 1.0),
            ADD CONSTRAINT ck_summary_facts_no_value_without_confidence
                CHECK (confidence > 0.0 OR (numeric_value IS NULL AND fact_value IS NULL))
        """)
    op.execute("ALTER TABLE rag.image_results DROP CONSTRAINT ck_image_results_palms")
    op.execute("ALTER TABLE rag.image_results RENAME COLUMN palms TO tree_count")
    op.execute("""
        ALTER TABLE rag.image_results
            ALTER COLUMN tree_count DROP NOT NULL,
            ALTER COLUMN geom DROP NOT NULL,
            ADD COLUMN is_selected BOOLEAN,
            ADD COLUMN coverage_pct NUMERIC(6, 2),
            ADD COLUMN area_m2 NUMERIC(12, 2),
            ADD CONSTRAINT ck_image_results_ranges CHECK (
                (coverage_pct IS NULL OR coverage_pct BETWEEN 0 AND 100)
                AND (area_m2 IS NULL OR area_m2 >= 0)
                AND (tree_count IS NULL OR tree_count >= 0))
        """)
    op.execute("ALTER TABLE rag.reports ALTER COLUMN format_version DROP NOT NULL, "
               "ALTER COLUMN generated_at DROP NOT NULL, ALTER COLUMN raw_text DROP NOT NULL")
    op.execute("ALTER TABLE rag.reports RENAME COLUMN format_version TO template_version")
