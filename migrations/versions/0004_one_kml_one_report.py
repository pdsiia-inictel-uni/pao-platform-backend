"""One KML layer and one PDF report per project."""

from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The application checks it first; these decide when two uploads arrive at once.
    # With a project that already has more than one, they fail and nothing is deleted.
    op.execute("CREATE UNIQUE INDEX uk_vector_layers_project ON vector_layers (project_id)")
    op.execute("CREATE UNIQUE INDEX uk_reports_project ON rag.reports (project_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS rag.uk_reports_project")
    op.execute("DROP INDEX IF EXISTS uk_vector_layers_project")
