"""Self-service onboarding, phone login, and per-WABA encrypted Meta tokens (unified Repo A + B).

Revision ID: 0007
Revises: 0006

Additive only:
* users.phone_number (nullable unique E.164 digits without '+') & users.last_login_at
* whatsapp_numbers.access_token_encrypted (Fernet-encrypted optional per-WABA token)
* SECURITY DEFINER helper `resolve_active_line(p_pnid, p_display)` so webhook gateway can resolve
  DB-registered WhatsApp lines across tenants without giving `zuvo_app` BYPASSRLS.
* SECURITY DEFINER helper `lookup_pnid_owner(p_pnid)` so team management can enforce global PNID
  uniqueness cleanly without leaking other tenants' rows.
"""
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

APP_ROLE = "zuvo_app"


def upgrade():
    op.execute(
        """
        ALTER TABLE users
          ADD COLUMN IF NOT EXISTS phone_number VARCHAR(20),
          ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_phone_number "
        "ON users (phone_number) WHERE phone_number IS NOT NULL"
    )
    op.execute(
        """
        ALTER TABLE whatsapp_numbers
          ADD COLUMN IF NOT EXISTS access_token_encrypted TEXT
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_whatsapp_numbers_meta_pnid "
        "ON whatsapp_numbers (meta_phone_number_id)"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION resolve_active_line(p_pnid TEXT, p_display TEXT DEFAULT NULL)
        RETURNS TABLE (
          tenant_id UUID,
          tenant_slug VARCHAR,
          tenant_name VARCHAR,
          worker_id UUID,
          worker_key VARCHAR,
          worker_name VARCHAR,
          role VARCHAR,
          whatsapp_number_id UUID,
          meta_phone_number_id VARCHAR,
          display_phone_number VARCHAR,
          status VARCHAR
        )
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public
        AS $$
          SELECT
            t.id, t.slug, t.name,
            w.id, w.worker_key, w.display_name, w.role,
            n.id, n.meta_phone_number_id, n.display_phone_number, n.status
          FROM whatsapp_numbers n
          JOIN tenants t ON t.id = n.tenant_id
          JOIN workers w ON w.id = n.worker_id
          WHERE n.status = 'ACTIVE'
            AND t.status IN ('ONBOARDING', 'ACTIVE')
            AND w.is_active = true
            AND (
              (p_pnid IS NOT NULL AND n.meta_phone_number_id = p_pnid)
              OR (p_display IS NOT NULL AND n.display_phone_number = p_display)
            )
          ORDER BY (n.meta_phone_number_id = p_pnid) DESC
          LIMIT 1;
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION lookup_pnid_owner(p_pnid TEXT)
        RETURNS TABLE (tenant_id UUID, number_id UUID, status VARCHAR)
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public
        AS $$
          SELECT n.tenant_id, n.id, n.status
          FROM whatsapp_numbers n
          WHERE n.meta_phone_number_id = p_pnid
          LIMIT 1;
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION resolve_active_line(TEXT, TEXT) FROM PUBLIC")
    op.execute(f"REVOKE ALL ON FUNCTION lookup_pnid_owner(TEXT) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION resolve_active_line(TEXT, TEXT) TO {APP_ROLE}")
    op.execute(f"GRANT EXECUTE ON FUNCTION lookup_pnid_owner(TEXT) TO {APP_ROLE}")


def downgrade():
    op.execute("DROP FUNCTION IF EXISTS lookup_pnid_owner(TEXT)")
    op.execute("DROP FUNCTION IF EXISTS resolve_active_line(TEXT, TEXT)")
    op.execute("DROP INDEX IF EXISTS ix_whatsapp_numbers_meta_pnid")
    op.execute("ALTER TABLE whatsapp_numbers DROP COLUMN IF EXISTS access_token_encrypted")
    op.execute("DROP INDEX IF EXISTS ix_users_phone_number")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS last_login_at, DROP COLUMN IF EXISTS phone_number")
