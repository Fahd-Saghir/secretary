"""letter style per language

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-22

The look of a letter (paper, margins, font, size, line spacing and where the
stamp image goes) can now be set per language. Every page and text value may be
empty, which means "use the letter template as it is", so an upgraded database
starts with an empty table and its letters look exactly as before.
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "letter_style",
        sa.Column("language", sa.String(length=10), nullable=False),
        sa.Column("paper", sa.String(length=10), nullable=True),
        sa.Column("margin_top_mm", sa.Double(), nullable=True),
        sa.Column("margin_bottom_mm", sa.Double(), nullable=True),
        sa.Column("margin_left_mm", sa.Double(), nullable=True),
        sa.Column("margin_right_mm", sa.Double(), nullable=True),
        sa.Column("font", sa.String(length=50), nullable=True),
        sa.Column("font_size_pt", sa.Double(), nullable=True),
        sa.Column("line_spacing", sa.Double(), nullable=True),
        sa.Column(
            "stamp_position",
            sa.String(length=20),
            server_default="bottom-right",
            nullable=False,
        ),
        sa.Column("stamp_x_mm", sa.Double(), server_default="0", nullable=False),
        sa.Column("stamp_y_mm", sa.Double(), server_default="0", nullable=False),
        sa.Column("stamp_width_mm", sa.Double(), server_default="40", nullable=False),
        sa.Column("stamp_rotation", sa.Double(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("language"),
    )


def downgrade() -> None:
    op.drop_table("letter_style")
