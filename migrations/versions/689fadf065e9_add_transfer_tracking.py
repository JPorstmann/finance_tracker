"""add transfer tracking

Revision ID: 689fadf065e9
Revises: 7d2cc48d2a8c
Create Date: 2026-10-11 18:54:31.149529

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '689fadf065e9'
down_revision: Union[str, Sequence[str], None] = '7d2cc48d2a8c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add transfer metadata and transfer tracking table."""
    op.add_column("accounts", sa.Column("card_number", sa.String(), nullable=True))
    op.add_column("transactions", sa.Column("counterparty_iban", sa.String(), nullable=True))
    op.add_column("transactions", sa.Column("counterparty_card_number", sa.String(), nullable=True))
    op.add_column("transactions", sa.Column("counterparty_reference", sa.String(), nullable=True))

    op.create_table(
        "transfers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_transaction_id", sa.Integer(), nullable=False),
        sa.Column("destination_transaction_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("match_method", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp()),
        sa.ForeignKeyConstraint(["source_transaction_id"], ["transactions.id"]),
        sa.ForeignKeyConstraint(["destination_transaction_id"], ["transactions.id"]),
        sa.UniqueConstraint(
            "source_transaction_id",
            "destination_transaction_id",
            name="uq_transfer_pair",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'rejected')",
            name="ck_transfer_status",
        ),
    )


def downgrade() -> None:
    """Remove transfer tracking schema."""
    op.drop_table("transfers")

    op.drop_column("transactions", "counterparty_reference")
    op.drop_column("transactions", "counterparty_card_number")
    op.drop_column("transactions", "counterparty_iban")

    op.drop_column("accounts", "card_number")