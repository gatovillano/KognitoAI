"""add daily quota columns to api_keys (Candado 3)

Revision ID: d3e4f5a6b7c8
Revises: c4d5e6f7a8b9
Create Date: 2026-12-11 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd3e4f5a6b7c8'
down_revision: Union[str, Sequence[str], None] = 'c4d5e6f7a8b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotente: ADD COLUMN IF NOT EXISTS (Postgres).
    op.execute("ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS daily_quota INTEGER")
    op.execute("ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS daily_usage INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS usage_date DATE")


def downgrade() -> None:
    op.execute("ALTER TABLE api_keys DROP COLUMN IF EXISTS usage_date")
    op.execute("ALTER TABLE api_keys DROP COLUMN IF EXISTS daily_usage")
    op.execute("ALTER TABLE api_keys DROP COLUMN IF EXISTS daily_quota")
