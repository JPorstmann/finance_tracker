"""add quarterly account configuration

Revision ID: 8bbeb5ae004f
Revises: 2d89ae20770a
Create Date: 2026-10-18 13:13:22.591901

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8bbeb5ae004f'
down_revision: Union[str, Sequence[str], None] = '2d89ae20770a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add optional quarterly statement configuration."""
    op.add_column(
        "accounts",
        sa.Column(
            "quarterly_folder",
            sa.String(),
            nullable=True,
        ),
    )

    op.add_column(
        "accounts",
        sa.Column(
            "quarterly_extractor",
            sa.String(),
            nullable=True,
        ),
    )


def downgrade() -> None:
    """Remove quarterly statement configuration."""
    op.drop_column(
        "accounts",
        "quarterly_extractor",
    )

    op.drop_column(
        "accounts",
        "quarterly_folder",
    )