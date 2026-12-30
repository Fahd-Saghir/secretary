"""files uploaded to a letter

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-30

Adds the table `document_file` (one row per file uploaded to a letter) and its
index. No existing row is read or changed.

The first statement is a data change on purpose: Python's sqlite3 opens its
transaction at the first data change, so the table, the index and the new
version number are one transaction and a failed upgrade can simply be retried.
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    # Changes nothing; it must stay the first statement (see the note above).
    conn.exec_driver_sql("UPDATE alembic_version SET version_num = version_num")
    op.create_table(
        "document_file",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("file", sa.String(length=500), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["document.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("file"),
    )
    op.create_index("ix_document_file_document", "document_file", ["document_id"])


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
