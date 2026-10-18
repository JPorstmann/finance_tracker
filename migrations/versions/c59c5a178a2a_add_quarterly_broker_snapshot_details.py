"""add quarterly broker snapshot details

Revision ID: c59c5a178a2a
Revises: 8bbeb5ae004f
Create Date: 2026-10-18 13:46:11.845087

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c59c5a178a2a'
down_revision: Union[str, Sequence[str], None] = '8bbeb5ae004f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add quarterly broker statement detail tables."""
    op.create_table(
        "broker_snapshot_positions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "broker_snapshot_id",
            sa.Integer(),
            sa.ForeignKey(
                "broker_snapshots.id",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column(
            "instrument_id",
            sa.Integer(),
            sa.ForeignKey("instruments.id"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("statement_price", sa.Float(), nullable=False),
        sa.Column("market_value", sa.Float(), nullable=False),
        sa.Column(
            "currency",
            sa.String(),
            nullable=False,
            server_default="EUR",
        ),
        sa.UniqueConstraint(
            "broker_snapshot_id",
            "instrument_id",
            name="uq_broker_snapshot_position",
        ),
    )

    op.create_table(
        "broker_snapshot_fees",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "broker_snapshot_id",
            sa.Integer(),
            sa.ForeignKey(
                "broker_snapshots.id",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("fee_type", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column(
            "currency",
            sa.String(),
            nullable=False,
            server_default="EUR",
        ),
    )

    op.create_table(
        "broker_snapshot_income",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "broker_snapshot_id",
            sa.Integer(),
            sa.ForeignKey(
                "broker_snapshots.id",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("income_type", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column(
            "currency",
            sa.String(),
            nullable=False,
            server_default="EUR",
        ),
    )

    op.create_table(
        "broker_snapshot_cashflows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "broker_snapshot_id",
            sa.Integer(),
            sa.ForeignKey(
                "broker_snapshots.id",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("flow_type", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column(
            "currency",
            sa.String(),
            nullable=False,
            server_default="EUR",
        ),
    )

    op.create_table(
        "broker_snapshot_trades",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "broker_snapshot_id",
            sa.Integer(),
            sa.ForeignKey(
                "broker_snapshots.id",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("trade_at", sa.String(), nullable=False),
        sa.Column("transaction_type", sa.String(), nullable=False),
        sa.Column("execution_venue", sa.String()),
        sa.Column(
            "instrument_id",
            sa.Integer(),
            sa.ForeignKey("instruments.id"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("unit_price", sa.Float()),
        sa.Column("fx_rate", sa.Float()),
        sa.Column("total_amount", sa.Float()),
        sa.Column("fee", sa.Float()),
        sa.Column(
            "currency",
            sa.String(),
            nullable=False,
            server_default="EUR",
        ),
    )

    op.create_table(
        "broker_snapshot_performance",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "broker_snapshot_id",
            sa.Integer(),
            sa.ForeignKey(
                "broker_snapshots.id",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("period_label", sa.String(), nullable=False),
        sa.Column("valuation_date", sa.String()),
        sa.Column("market_value", sa.Float()),
        sa.Column("net_flow", sa.Float()),
        sa.Column("portfolio_return_period", sa.Float()),
        sa.Column("portfolio_return_since_start", sa.Float()),
        sa.Column("benchmark_return_period", sa.Float()),
        sa.Column("benchmark_return_since_start", sa.Float()),
    )

    op.create_index(
        "ix_broker_snapshot_positions_snapshot",
        "broker_snapshot_positions",
        ["broker_snapshot_id"],
    )

    op.create_index(
        "ix_broker_snapshot_trades_snapshot",
        "broker_snapshot_trades",
        ["broker_snapshot_id"],
    )

    op.create_index(
        "ix_broker_snapshot_performance_snapshot",
        "broker_snapshot_performance",
        ["broker_snapshot_id"],
    )


def downgrade() -> None:
    """Remove quarterly broker statement detail tables."""
    op.drop_index(
        "ix_broker_snapshot_performance_snapshot",
        table_name="broker_snapshot_performance",
    )
    op.drop_index(
        "ix_broker_snapshot_trades_snapshot",
        table_name="broker_snapshot_trades",
    )
    op.drop_index(
        "ix_broker_snapshot_positions_snapshot",
        table_name="broker_snapshot_positions",
    )

    op.drop_table("broker_snapshot_performance")
    op.drop_table("broker_snapshot_trades")
    op.drop_table("broker_snapshot_cashflows")
    op.drop_table("broker_snapshot_income")
    op.drop_table("broker_snapshot_fees")
    op.drop_table("broker_snapshot_positions")