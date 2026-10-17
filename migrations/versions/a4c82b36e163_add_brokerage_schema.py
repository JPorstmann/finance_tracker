"""add brokerage schema

Revision ID: a4c82b36e163
Revises: 689fadf065e9
Create Date: 2026-10-17 13:45:27.873463

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a4c82b36e163'
down_revision: Union[str, Sequence[str], None] = '689fadf065e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add brokerage transaction, instrument, price, and snapshot tables."""
    op.create_table(
        "instruments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("isin", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("instrument_type", sa.String(), nullable=True),
        sa.Column("currency", sa.String(), nullable=True),
        sa.Column("ticker", sa.String(), nullable=True),
        sa.Column("exchange", sa.String(), nullable=True),
        sa.Column("price_lookup_key", sa.String(), nullable=True),
        sa.UniqueConstraint("isin", name="uq_instruments_isin"),
    )

    op.create_table(
        "broker_transactions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("source_file_id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("booking_date", sa.Date(), nullable=False),
        sa.Column("value_date", sa.Date(), nullable=True),
        sa.Column("transaction_type", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("quantity", sa.Float(), nullable=True),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("fees", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["source_file_id"], ["source_files.id"]),
        sa.ForeignKeyConstraint(["instrument_id"], ["instruments.id"]),
    )

    op.create_table(
        "security_prices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("price_date", sa.Date(), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column(
            "retrieved_at",
            sa.DateTime(),
            server_default=sa.func.current_timestamp(),
        ),
        sa.ForeignKeyConstraint(["instrument_id"], ["instruments.id"]),
        sa.UniqueConstraint(
            "instrument_id",
            "price_date",
            "source",
            name="uq_security_price",
        ),
    )

    op.create_table(
        "broker_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("source_file_id", sa.Integer(), nullable=True),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("securities_value", sa.Float(), nullable=True),
        sa.Column("cash_value", sa.Float(), nullable=True),
        sa.Column("total_value", sa.Float(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.current_timestamp(),
        ),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["source_file_id"], ["source_files.id"]),
        sa.UniqueConstraint(
            "account_id",
            "date",
            "source",
            name="uq_broker_snapshot",
        ),
        sa.CheckConstraint(
            "source IN ('statement', 'manual', 'reconstructed')",
            name="ck_broker_snapshot_source",
        ),
    )

    op.create_index(
        "ix_broker_transactions_account_date",
        "broker_transactions",
        ["account_id", "booking_date"],
    )

    op.create_index(
        "ix_broker_transactions_instrument_date",
        "broker_transactions",
        ["instrument_id", "booking_date"],
    )

    op.create_index(
        "ix_security_prices_instrument_date",
        "security_prices",
        ["instrument_id", "price_date"],
    )

    op.create_index(
        "ix_broker_snapshots_account_date",
        "broker_snapshots",
        ["account_id", "date"],
    )


def downgrade() -> None:
    """Remove brokerage schema."""
    op.drop_index(
        "ix_broker_snapshots_account_date",
        table_name="broker_snapshots",
    )
    op.drop_index(
        "ix_security_prices_instrument_date",
        table_name="security_prices",
    )
    op.drop_index(
        "ix_broker_transactions_instrument_date",
        table_name="broker_transactions",
    )
    op.drop_index(
        "ix_broker_transactions_account_date",
        table_name="broker_transactions",
    )

    op.drop_table("broker_snapshots")
    op.drop_table("security_prices")
    op.drop_table("broker_transactions")
    op.drop_table("instruments")
