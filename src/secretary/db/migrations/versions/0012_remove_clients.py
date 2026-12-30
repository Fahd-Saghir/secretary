"""remove the client records

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-30

Clients are gone: a project keeps its own Client text and a letter keeps the
name of the client it was filed under as plain text (`document.client_name`).
Projects with an empty Client text get their first linked client's name (first
by name, as in 0011). Then the client tables, their links and `document.client_id`
are dropped.

SQLite cannot drop a column that is part of a foreign key, so `document` is
rebuilt. Rows that point at it (invoices, letter contacts) are set aside first
and put back afterwards, so no foreign key is ever broken in between.

The first statement is a data change on purpose: Python's sqlite3 opens its
transaction at the first data change, so everything below is one transaction
and a failure rolls back completely.
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

_FILL_CLIENT = """
UPDATE project SET client_name = COALESCE((
    SELECT c.name FROM client AS c
    JOIN client_project AS cp ON cp.client_id = c.id
    WHERE cp.project_id = project.id
    ORDER BY lower(c.name), c.name LIMIT 1), '')
WHERE client_name = ''
"""

_DOCUMENT_COLUMNS = [
    "id",
    "ref",
    "message_type_id",
    "project_id",
    "authority_id",
    "language",
    "doc_date",
    "params",
    "subject",
    "body",
    "body_html",
    "to_addresses",
    "cc_addresses",
    "bcc_address",
    "official",
    "status",
    "error",
    "docx_file",
    "pdf_file",
    "created_at",
    "sent_at",
]

_CREATE_DOCUMENT = """
CREATE TABLE document (
    id INTEGER NOT NULL,
    ref VARCHAR(100) NOT NULL,
    message_type_id INTEGER NOT NULL,
    client_name VARCHAR(200) NOT NULL,
    project_id INTEGER NOT NULL,
    authority_id INTEGER,
    language VARCHAR(10) NOT NULL,
    doc_date DATE NOT NULL,
    params JSON NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    body_html TEXT,
    to_addresses JSON NOT NULL,
    cc_addresses JSON NOT NULL,
    bcc_address VARCHAR(320) NOT NULL,
    official BOOLEAN DEFAULT '1' NOT NULL,
    status VARCHAR(20) NOT NULL,
    error TEXT NOT NULL,
    docx_file VARCHAR(500) NOT NULL,
    pdf_file VARCHAR(500) NOT NULL,
    created_at DATETIME NOT NULL,
    sent_at DATETIME,
    PRIMARY KEY (id),
    FOREIGN KEY(message_type_id) REFERENCES message_type (id),
    FOREIGN KEY(project_id) REFERENCES project (id),
    FOREIGN KEY(authority_id) REFERENCES authority (id),
    UNIQUE (ref)
)
"""

_INDEXES = (
    "CREATE INDEX ix_document_project ON document (project_id, created_at)",
    "CREATE INDEX ix_document_created ON document (created_at)",
    "CREATE INDEX ix_document_authority ON document (authority_id)",
)


def _save(conn, sql: str) -> tuple[list[str], list[tuple]]:
    result = conn.exec_driver_sql(sql)
    columns = list(result.keys())
    return columns, [tuple(r) for r in result.fetchall()]


def _restore(conn, table: str, saved: tuple[list[str], list[tuple]]) -> None:
    columns, rows = saved
    if not rows:
        return
    names = ", ".join(columns)
    marks = ", ".join(["?"] * len(columns))
    conn.exec_driver_sql(f"INSERT INTO {table} ({names}) VALUES ({marks})", rows)


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql(_FILL_CLIENT)  # must stay the first statement

    columns = ", ".join(f"d.{c}" for c in _DOCUMENT_COLUMNS)
    documents = _save(
        conn,
        f"SELECT {columns}, COALESCE(c.name, p.client_name, '') AS client_name FROM document AS d "
        "LEFT JOIN client AS c ON c.id = d.client_id "
        "LEFT JOIN project AS p ON p.id = d.project_id ORDER BY d.id",
    )
    invoices = _save(conn, "SELECT * FROM invoice")
    contacts = _save(conn, "SELECT * FROM document_contact")
    for table in ("invoice", "document_contact", "document"):
        conn.exec_driver_sql(f"DELETE FROM {table}")
    conn.exec_driver_sql("DROP TABLE document")

    conn.exec_driver_sql(_CREATE_DOCUMENT)
    for statement in _INDEXES:
        conn.exec_driver_sql(statement)
    _restore(conn, "document", documents)
    _restore(conn, "invoice", invoices)
    _restore(conn, "document_contact", contacts)

    for table in ("client_project", "client_authority", "client"):
        conn.exec_driver_sql(f"DROP TABLE {table}")


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
