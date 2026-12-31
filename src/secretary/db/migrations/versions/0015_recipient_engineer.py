"""engineer name on a recipient

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-31

Adds the column `recipient.engineer` (text, empty for every existing recipient).
No table is rebuilt and no existing value is changed.

The first statement is a data change on purpose: Python's sqlite3 opens its
transaction at the first data change, so the new column and the new version
number are one transaction and a failed upgrade can simply be retried.
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    # Changes nothing; it must stay the first statement (see the note above).
    conn.exec_driver_sql("UPDATE alembic_version SET version_num = version_num")
    op.add_column(
        "recipient",
        sa.Column("engineer", sa.String(length=200), server_default="", nullable=False),
    )


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
