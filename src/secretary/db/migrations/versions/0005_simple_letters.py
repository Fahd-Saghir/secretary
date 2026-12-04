"""letters: client address, fixed texts

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04

Message types no longer have their own fields, Word files, categories or body
modes: one letter template per language is shared, and the subject and text
are fixed per message type. Clients gain an address block for the letter.
Invoice amounts and due dates are now fixed inputs, so the field mapping goes.
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "client", sa.Column("address", sa.Text(), server_default="", nullable=False)
    )
    op.execute("DELETE FROM custom_field_def WHERE scope = 'message_type'")
    # Plain DROP COLUMN (SQLite 3.35+): rebuilding message_type the batch way
    # fails while documents and templates still point at it.
    for column in ("category", "body_mode", "amount_field_key", "due_date_field_key"):
        op.execute(f"ALTER TABLE message_type DROP COLUMN {column}")
    op.execute("ALTER TABLE message_template DROP COLUMN template_file")


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
