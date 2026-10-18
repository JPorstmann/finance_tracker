"""add broker transaction parsing metadata

Revision ID: ceb2ed23f7ed
Revises: a4c82b36e163
Create Date: 2026-10-17 15:08:40.035064

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ceb2ed23f7ed'
down_revision: Union[str, Sequence[str], None] = 'a4c82b36e163'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add brokerage parsing metadata."""
    with op.batch_alter_table("broker_transactions") as batch_op:
        batch_op.add_column(
            sa.Column(
                "transaction_subtype",
                sa.String(),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "raw_detail",
                sa.String(),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "parse_status",
                sa.String(),
                nullable=False,
                server_default="parsed",
            )
        )
        batch_op.add_column(
            sa.Column(
                "parse_message",
                sa.String(),
                nullable=True,
            )
        )

        batch_op.create_check_constraint(
            "ck_broker_transaction_parse_status",
            "parse_status IN ('parsed', 'partial', 'unclassified')",
        )


def downgrade() -> None:
    """Remove brokerage parsing metadata."""
    with op.batch_alter_table("broker_transactions") as batch_op:
        batch_op.drop_constraint(
            "ck_broker_transaction_parse_status",
            type_="check",
        )

        batch_op.drop_column("parse_message")
        batch_op.drop_column("parse_status")
        batch_op.drop_column("raw_detail")
        batch_op.drop_column("transaction_subtype")