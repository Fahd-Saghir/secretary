"""ref formats and invoices

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-04

message_type gains ref_format and ref_scope. ref_sequence gains scope_key as
part of its primary key (a table rebuild: SQLite cannot change a primary key).
New table: invoice.
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("message_type") as batch:
        batch.add_column(
            sa.Column("ref_format", sa.String(200), server_default="", nullable=False)
        )
        batch.add_column(
            sa.Column(
                "ref_scope", sa.String(20), server_default="continuous", nullable=False
            )
        )

    op.execute("DROP TABLE IF EXISTS ref_sequence_new")  # a rerun after a failed try
    op.create_table(
        "ref_sequence_new",
        sa.Column("message_type_id", sa.Integer(), nullable=False),
        sa.Column("scope_key", sa.String(length=20), nullable=False),
        sa.Column("last_value", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["message_type_id"], ["message_type.id"]),
        sa.PrimaryKeyConstraint("message_type_id", "scope_key"),
    )
    op.execute(
        "INSERT INTO ref_sequence_new (message_type_id, scope_key, last_value) "
        "SELECT message_type_id, '', last_value FROM ref_sequence"
    )
    op.drop_table("ref_sequence")
    op.rename_table("ref_sequence_new", "ref_sequence")

    op.create_table(
        "invoice",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.String(length=40), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("paid_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["document.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id"),
    )
    op.create_index("ix_invoice_open", "invoice", ["paid_date", "due_date"])


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
