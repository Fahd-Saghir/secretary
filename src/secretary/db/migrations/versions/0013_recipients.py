"""authorities become recipients

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-30

The table `authority` is renamed `recipient`, its link table to projects is
renamed `project_recipient` and the letter's link column becomes
`document.recipient_id`. SQLite renames tables and columns in place and also
rewrites the foreign keys that point at them, so no table is rebuilt and no row
is copied. The `contact` and `document_contact` tables are left as they are:
they are hidden data from older versions.

The first statement is a data change on purpose: Python's sqlite3 opens its
transaction at the first data change, so everything below is one transaction
and a failure rolls back completely.
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

_STATEMENTS = (
    "ALTER TABLE authority RENAME TO recipient",
    "ALTER TABLE project_authority RENAME TO project_recipient",
    "ALTER TABLE project_recipient RENAME COLUMN authority_id TO recipient_id",
    "DROP INDEX ix_document_authority",
    "ALTER TABLE document RENAME COLUMN authority_id TO recipient_id",
    "CREATE INDEX ix_document_recipient ON document (recipient_id)",
)


def upgrade() -> None:
    conn = op.get_bind()
    # Changes nothing; it must stay the first statement (see the note above).
    conn.exec_driver_sql("UPDATE alembic_version SET version_num = version_num")
    for statement in _STATEMENTS:
        conn.exec_driver_sql(statement)


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
