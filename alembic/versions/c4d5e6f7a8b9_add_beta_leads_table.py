"""add beta_leads table

Revision ID: c4d5e6f7a8b9
Revises: 8b2c3d4e5f6a, 919e3d484188, 9a1b2c3d4e5f
Create Date: 2026-12-10 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c4d5e6f7a8b9'
down_revision: Union[str, Sequence[str], None] = ('8b2c3d4e5f6a', '919e3d484188', '9a1b2c3d4e5f')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS beta_leads (
      id UUID PRIMARY KEY,
      nombre TEXT NOT NULL,
      organizacion TEXT NOT NULL DEFAULT '',
      email TEXT NOT NULL,
      categoria TEXT NOT NULL DEFAULT 'beta_tester',
      mensaje TEXT NOT NULL DEFAULT '',
      dark_social_source TEXT NOT NULL DEFAULT '',
      utm_source TEXT NOT NULL DEFAULT '',
      utm_medium TEXT NOT NULL DEFAULT '',
      utm_campaign TEXT NOT NULL DEFAULT '',
      utm_content TEXT NOT NULL DEFAULT '',
      utm_term TEXT NOT NULL DEFAULT '',
      referrer TEXT NOT NULL DEFAULT '',
      consent_accepted BOOLEAN NOT NULL,
      policy_version TEXT NOT NULL,
      accepted_at TIMESTAMPTZ NOT NULL,
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_beta_leads_email ON beta_leads (email);")
    op.execute("CREATE INDEX IF NOT EXISTS ix_beta_leads_created_at ON beta_leads (created_at);")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_beta_leads_created_at;")
    op.execute("DROP INDEX IF EXISTS ix_beta_leads_email;")
    op.execute("DROP TABLE IF EXISTS beta_leads;")
