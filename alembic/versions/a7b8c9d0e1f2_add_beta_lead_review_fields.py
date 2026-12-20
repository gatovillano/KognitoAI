"""add beta_lead review fields and invitation link

Revision ID: a7b8c9d0e1f2
Revises: f1a2b3c4d5e6
Create Date: 2026-12-19 12:00:00.000000

Extiende `beta_leads` para el flujo de revisión administrativa:
estado, notas internas, auditoría de revisión, invitación emitida y
estado del correo de aprobación. Migración aditiva e idempotente:
las filas existentes quedan en `pending` y `invitation_tokens` no se toca.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a7b8c9d0e1f2'
down_revision: Union[str, Sequence[str], None] = 'f1a2b3c4d5e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE beta_leads ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'pending';
    ALTER TABLE beta_leads ADD COLUMN IF NOT EXISTS admin_notes TEXT;
    ALTER TABLE beta_leads ADD COLUMN IF NOT EXISTS reviewed_by UUID;
    ALTER TABLE beta_leads ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ;
    ALTER TABLE beta_leads ADD COLUMN IF NOT EXISTS invitation_token_id UUID;
    ALTER TABLE beta_leads ADD COLUMN IF NOT EXISTS email_status VARCHAR(20);
    ALTER TABLE beta_leads ADD COLUMN IF NOT EXISTS email_sent_at TIMESTAMPTZ;
    ALTER TABLE beta_leads ADD COLUMN IF NOT EXISTS email_error VARCHAR(255);
    ALTER TABLE beta_leads ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
    """)
    op.execute("""
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_beta_leads_reviewed_by_accounts'
      ) THEN
        ALTER TABLE beta_leads
          ADD CONSTRAINT fk_beta_leads_reviewed_by_accounts
          FOREIGN KEY (reviewed_by) REFERENCES accounts (id);
      END IF;
      IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_beta_leads_invitation_token_id'
      ) THEN
        ALTER TABLE beta_leads
          ADD CONSTRAINT fk_beta_leads_invitation_token_id
          FOREIGN KEY (invitation_token_id) REFERENCES invitation_tokens (id);
      END IF;
    END $$;
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_beta_leads_status_created_at "
        "ON beta_leads (status, created_at);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_beta_leads_invitation_token_id "
        "ON beta_leads (invitation_token_id);"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_beta_leads_invitation_token_id;")
    op.execute("DROP INDEX IF EXISTS ix_beta_leads_status_created_at;")
    op.execute("ALTER TABLE beta_leads DROP CONSTRAINT IF EXISTS fk_beta_leads_invitation_token_id;")
    op.execute("ALTER TABLE beta_leads DROP CONSTRAINT IF EXISTS fk_beta_leads_reviewed_by_accounts;")
    op.execute("""
    ALTER TABLE beta_leads
      DROP COLUMN IF EXISTS updated_at,
      DROP COLUMN IF EXISTS email_error,
      DROP COLUMN IF EXISTS email_sent_at,
      DROP COLUMN IF EXISTS email_status,
      DROP COLUMN IF EXISTS invitation_token_id,
      DROP COLUMN IF EXISTS reviewed_at,
      DROP COLUMN IF EXISTS reviewed_by,
      DROP COLUMN IF EXISTS admin_notes,
      DROP COLUMN IF EXISTS status;
    """)
