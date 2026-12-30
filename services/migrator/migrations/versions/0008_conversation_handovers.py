"""Conversation handovers & internal staff notifications.

Revision ID: 0008
Revises: 0007

Additive only: creates RLS-protected `conversation_handovers` table so owners/managers can
assign customer conversations to another salesperson with an internal note and track unread
notifications (and optional WhatsApp alert status).
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

APP_ROLE = "zuvo_app"
CURRENT_TENANT = "NULLIF(current_setting('app.current_tenant', true), '')::uuid"


def upgrade():
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS conversation_handovers (
          id               UUID PRIMARY KEY,
          tenant_id        UUID NOT NULL REFERENCES tenants(id),
          conversation_id  UUID NOT NULL REFERENCES conversations(id),
          lead_id          UUID REFERENCES leads(id),
          from_worker_id   UUID REFERENCES workers(id),
          to_worker_id     UUID NOT NULL REFERENCES workers(id),
          actor            VARCHAR(128) NOT NULL,
          note             TEXT NOT NULL DEFAULT '',
          wa_notified      BOOLEAN NOT NULL DEFAULT false,
          read_at          TIMESTAMPTZ,
          created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_handovers_to_worker_unread "
        "ON conversation_handovers (tenant_id, to_worker_id, read_at, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_handovers_conversation "
        "ON conversation_handovers (tenant_id, conversation_id, created_at DESC)"
    )
    op.execute("ALTER TABLE conversation_handovers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE conversation_handovers FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON conversation_handovers")
    op.execute(
        "CREATE POLICY tenant_isolation ON conversation_handovers "
        f"USING (tenant_id = {CURRENT_TENANT}) WITH CHECK (tenant_id = {CURRENT_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON conversation_handovers TO {APP_ROLE}")


def downgrade():
    op.execute("DROP TABLE IF EXISTS conversation_handovers")
