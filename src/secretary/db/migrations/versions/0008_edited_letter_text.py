"""keep the letter text as edited on the page (bold, sizes, lists)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-14

A letter's text can now be formatted on the page before it is made. The clean
HTML of that text is kept on the document next to the plain `body` text, so the
archive files and the Send log still agree. Documents made earlier have none.
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document", sa.Column("body_html", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("document") as batch:
        batch.drop_column("body_html")
