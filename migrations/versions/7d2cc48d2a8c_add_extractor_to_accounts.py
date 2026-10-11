"""add extractor to accounts

Revision ID: 7d2cc48d2a8c
Revises: 
Create Date: 2026-10-11 15:34:41.840432

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7d2cc48d2a8c'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column("extractor", sa.String(), nullable=True),
    )

    op.execute(
        """
        UPDATE accounts
        SET extractor = 'sparkasse'
        WHERE extractor IS NULL
        """
    )

    with op.batch_alter_table("accounts") as batch_op:
        batch_op.alter_column(
            "extractor",
            existing_type=sa.String(),
            nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("accounts") as batch_op:
        batch_op.drop_column("extractor")
