"""add instrument market data mapping

Revision ID: 2d89ae20770a
Revises: ceb2ed23f7ed
Create Date: 2026-10-17 19:45:08.273478

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '2d89ae20770a'
down_revision: Union[str, Sequence[str], None] = 'ceb2ed23f7ed'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add market-data resolution fields to instruments."""
    with op.batch_alter_table("instruments") as batch_op:
        batch_op.add_column(
            sa.Column(
                "figi",
                sa.String(),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "mic_code",
                sa.String(),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "price_provider",
                sa.String(),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "mapping_status",
                sa.String(),
                nullable=False,
                server_default="unresolved",
            )
        )

        batch_op.create_check_constraint(
            "ck_instrument_mapping_status",
            """
            mapping_status IN (
                'unresolved',
                'auto_resolved',
                'confirmed',
                'ambiguous'
            )
            """,
        )


def downgrade() -> None:
    """Remove instrument market-data resolution fields."""
    with op.batch_alter_table("instruments") as batch_op:
        batch_op.drop_constraint(
            "ck_instrument_mapping_status",
            type_="check",
        )

        batch_op.drop_column("mapping_status")
        batch_op.drop_column("price_provider")
        batch_op.drop_column("mic_code")
        batch_op.drop_column("figi")