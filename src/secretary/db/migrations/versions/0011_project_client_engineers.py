"""project: client name and three engineers

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-30

A project gets a plain-text client and up to three engineers (a name and an email
each). Existing projects start with the first client they are linked to today
(first by name); the client records and links themselves are not touched.
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

_COLUMNS = {
    "client_name": 200,
    **{f"engineer{n}_name": 200 for n in (1, 2, 3)},
    **{f"engineer{n}_email": 320 for n in (1, 2, 3)},
}

_FILL_CLIENT = """
UPDATE project SET client_name = COALESCE((
    SELECT c.name FROM client AS c
    JOIN client_project AS cp ON cp.client_id = c.id
    WHERE cp.project_id = project.id
    ORDER BY lower(c.name), c.name LIMIT 1), '')
WHERE client_name = ''
"""


def upgrade() -> None:
    for column, length in _COLUMNS.items():
        op.add_column(
            "project",
            sa.Column(
                column, sa.String(length=length), server_default="", nullable=False
            ),
        )
    op.execute(_FILL_CLIENT)


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
