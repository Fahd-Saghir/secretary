"""fixed reference numbers per project, official/unofficial letters

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08

References are now SRM/<project code>/<number> with one counter per project,
so the per-message-type counters are no longer used (the old table and the
message type format columns stay, unused). Documents remember whether the
letter was sent as official (with the stamp).
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_ref_sequence",
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id")),
        sa.Column("last_value", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("project_id"),
    )
    op.add_column(
        "document",
        sa.Column("official", sa.Boolean(), server_default="1", nullable=False),
    )


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
