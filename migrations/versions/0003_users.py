"""Users (administrator and publishers), their sessions and project ownership."""

from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE users (
            id                    UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
            first_names           VARCHAR(100)  NOT NULL,
            last_names            VARCHAR(100)  NOT NULL,
            -- Always stored in lower case: the unique index is the authority.
            email                 VARCHAR(254)  NOT NULL,
            password_hash         TEXT          NOT NULL,
            role                  VARCHAR(10)   NOT NULL,
            must_change_password  BOOLEAN       NOT NULL DEFAULT TRUE,
            CONSTRAINT ck_users_role  CHECK (role IN ('ADMIN', 'PUBLISHER')),
            CONSTRAINT ck_users_email CHECK (email = lower(email) AND email LIKE '%_@_%'),
            CONSTRAINT ck_users_names CHECK (length(btrim(first_names)) > 0
                                             AND length(btrim(last_names)) > 0)
        );
        CREATE UNIQUE INDEX uk_users_email ON users (email);
        -- There is exactly one administrator: never a second one...
        CREATE UNIQUE INDEX uk_users_single_admin ON users (role) WHERE role = 'ADMIN';

        -- ...and the one there is can neither be deleted nor demoted, whatever
        -- the application does: the last line of defence is the database.
        CREATE FUNCTION protect_admin() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND OLD.role = 'ADMIN' THEN
                RAISE EXCEPTION 'the administrator cannot be deleted';
            END IF;
            IF TG_OP = 'UPDATE' AND OLD.role IS DISTINCT FROM NEW.role THEN
                RAISE EXCEPTION 'the role of a user cannot change';
            END IF;
            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END $$;
        CREATE TRIGGER tg_users_protect_admin BEFORE DELETE OR UPDATE OF role ON users
            FOR EACH ROW EXECUTE FUNCTION protect_admin();

        CREATE TABLE user_sessions (
            token_hash   CHAR(64)     PRIMARY KEY,
            user_id      UUID         NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            expires_at   TIMESTAMPTZ  NOT NULL
        );
        CREATE INDEX ix_user_sessions_user ON user_sessions (user_id);
        CREATE INDEX ix_user_sessions_expiry ON user_sessions (expires_at);

        ALTER TABLE projects
            -- RESTRICT: deleting a publisher deletes their projects FIRST, through
            -- the application, which also withdraws layers and PDF files.
            ADD COLUMN owner_id     UUID REFERENCES users (id) ON DELETE RESTRICT,
            ADD COLUMN status       VARCHAR(10) NOT NULL DEFAULT 'DRAFT',
            ADD COLUMN published_at TIMESTAMPTZ,
            ADD CONSTRAINT ck_projects_status CHECK (status IN ('DRAFT', 'PUBLISHED')),
            ADD CONSTRAINT ck_projects_published CHECK (
                (status = 'PUBLISHED') = (published_at IS NOT NULL));

        -- Until now every project was public: they stay so.
        UPDATE projects SET status = 'PUBLISHED', published_at = created_at;
        CREATE INDEX ix_projects_owner ON projects (owner_id);
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX IF EXISTS ix_projects_owner;
        ALTER TABLE projects DROP CONSTRAINT IF EXISTS ck_projects_published,
                             DROP CONSTRAINT IF EXISTS ck_projects_status,
                             DROP COLUMN IF EXISTS published_at,
                             DROP COLUMN IF EXISTS status,
                             DROP COLUMN IF EXISTS owner_id;
        DROP TABLE IF EXISTS user_sessions;
        DROP TABLE IF EXISTS users;
        DROP FUNCTION IF EXISTS protect_admin();
    """)
