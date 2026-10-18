"""support broker transfers

Revision ID: 811b5eb1eb55
Revises: c59c5a178a2a
Create Date: 2026-10-18 21:43:34.405938

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '811b5eb1eb55'
down_revision: Union[str, Sequence[str], None] = 'c59c5a178a2a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Allow transfer endpoints to reference cash or broker transactions."""
    with op.batch_alter_table("transfers") as batch_op:
        batch_op.alter_column(
            "source_transaction_id",
            existing_type=sa.Integer(),
            nullable=True,
        )
        batch_op.alter_column(
            "destination_transaction_id",
            existing_type=sa.Integer(),
            nullable=True,
        )

        batch_op.add_column(
            sa.Column(
                "source_broker_transaction_id",
                sa.Integer(),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "destination_broker_transaction_id",
                sa.Integer(),
                nullable=True,
            )
        )

        batch_op.create_foreign_key(
            "fk_transfers_source_broker_transaction",
            "broker_transactions",
            ["source_broker_transaction_id"],
            ["id"],
        )

        batch_op.create_foreign_key(
            "fk_transfers_destination_broker_transaction",
            "broker_transactions",
            ["destination_broker_transaction_id"],
            ["id"],
        )

        batch_op.create_check_constraint(
            "ck_transfers_source_endpoint",
            """
            (
                source_transaction_id IS NOT NULL
                AND source_broker_transaction_id IS NULL
            )
            OR
            (
                source_transaction_id IS NULL
                AND source_broker_transaction_id IS NOT NULL
            )
            """,
        )

        batch_op.create_check_constraint(
            "ck_transfers_destination_endpoint",
            """
            (
                destination_transaction_id IS NOT NULL
                AND destination_broker_transaction_id IS NULL
            )
            OR
            (
                destination_transaction_id IS NULL
                AND destination_broker_transaction_id IS NOT NULL
            )
            """,
        )


def downgrade() -> None:
    """Remove broker transfer endpoints."""
    with op.batch_alter_table("transfers") as batch_op:
        batch_op.drop_constraint(
            "ck_transfers_destination_endpoint",
            type_="check",
        )
        batch_op.drop_constraint(
            "ck_transfers_source_endpoint",
            type_="check",
        )

        batch_op.drop_constraint(
            "fk_transfers_destination_broker_transaction",
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            "fk_transfers_source_broker_transaction",
            type_="foreignkey",
        )

        batch_op.drop_column("destination_broker_transaction_id")
        batch_op.drop_column("source_broker_transaction_id")

        batch_op.alter_column(
            "destination_transaction_id",
            existing_type=sa.Integer(),
            nullable=False,
        )
        batch_op.alter_column(
            "source_transaction_id",
            existing_type=sa.Integer(),
            nullable=False,
        )
