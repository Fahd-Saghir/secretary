"""clients, projects and contacts are independent records

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-10

A project or contact no longer belongs to exactly one client. The three kinds
are separate lists joined by optional many-to-many link tables, and a letter
may be sent without a client. Existing links are kept. Project names and
contact emails must now be unique on their own: a name used by projects of
two clients gets the client's name added, and a contact that was entered for
two clients becomes one contact linked to both.

SQLite cannot drop a column that is part of a unique constraint, so the three
tables are rebuilt. Rows that point at them (documents, invoices, reference
counters) are set aside first and put back afterwards, so no foreign key is
ever broken in between.
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def _link_table(name: str, left: str, right: str) -> None:
    op.create_table(
        name,
        sa.Column(f"{left}_id", sa.Integer(), sa.ForeignKey(f"{left}.id")),
        sa.Column(f"{right}_id", sa.Integer(), sa.ForeignKey(f"{right}.id")),
        sa.PrimaryKeyConstraint(f"{left}_id", f"{right}_id"),
    )


def _save(conn, table: str) -> tuple[list[str], list[tuple]]:
    result = conn.exec_driver_sql(f"SELECT * FROM {table}")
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

    # ---- set aside everything that points at project / document -------------
    sequences = _save(conn, "project_ref_sequence")
    documents = _save(conn, "document")
    invoices = _save(conn, "invoice")
    for table in ("invoice", "document", "project_ref_sequence"):
        conn.exec_driver_sql(f"DELETE FROM {table}")

    # ---- projects: unique names, links remembered from client_id ------------
    projects = conn.exec_driver_sql(
        "SELECT p.id, p.client_id, p.name, c.name FROM project p "
        "JOIN client c ON c.id = p.client_id ORDER BY p.id"
    ).fetchall()
    seen: set[str] = set()
    names: dict[int, str] = {}
    client_projects: list[tuple[int, int]] = []
    for pid, client_id, name, client_name in projects:
        new = name
        if new.casefold() in seen:
            new = f"{name} ({client_name})"
            n = 2
            while new.casefold() in seen:
                new = f"{name} ({client_name} {n})"
                n += 1
        seen.add(new.casefold())
        names[pid] = new
        client_projects.append((client_id, pid))
    conn.exec_driver_sql(
        """CREATE TABLE project_new (
            id INTEGER NOT NULL,
            name VARCHAR(200) NOT NULL,
            code VARCHAR(50) NOT NULL,
            notes TEXT NOT NULL,
            status VARCHAR(20) NOT NULL,
            custom_values JSON NOT NULL,
            archived BOOLEAN NOT NULL,
            created_at DATETIME NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (name)
        )"""
    )
    for pid, *rest in conn.exec_driver_sql(
        "SELECT id, code, notes, status, custom_values, archived, created_at "
        "FROM project"
    ).fetchall():
        conn.execute(
            sa.text(
                "INSERT INTO project_new (id, name, code, notes, status, "
                "custom_values, archived, created_at) VALUES (:id, :name, :code, "
                ":notes, :status, :cv, :archived, :created)"
            ),
            {
                "id": pid,
                "name": names[pid],
                "code": rest[0],
                "notes": rest[1],
                "status": rest[2],
                "cv": rest[3],
                "archived": rest[4],
                "created": rest[5],
            },
        )
    conn.exec_driver_sql("DROP TABLE project")
    conn.exec_driver_sql("ALTER TABLE project_new RENAME TO project")

    # ---- contacts: one row per email, linked to every client that had it ----
    rows = conn.exec_driver_sql(
        "SELECT id, client_id, lower(email) FROM contact ORDER BY id"
    ).fetchall()
    keeper: dict[str, int] = {}
    client_contacts: set[tuple[int, int]] = set()
    dropped: set[int] = set()
    for cid, client_id, email in rows:
        first = keeper.setdefault(email, cid)
        client_contacts.add((client_id, first))
        if first != cid:
            dropped.add(cid)
    conn.exec_driver_sql(
        """CREATE TABLE contact_new (
            id INTEGER NOT NULL,
            name VARCHAR(200) NOT NULL,
            email VARCHAR(320) NOT NULL,
            role VARCHAR(200) NOT NULL,
            language VARCHAR(10) NOT NULL,
            archived BOOLEAN NOT NULL,
            created_at DATETIME NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (email)
        )"""
    )
    for row in conn.exec_driver_sql(
        "SELECT id, name, lower(email), role, language, archived, created_at "
        "FROM contact ORDER BY id"
    ).fetchall():
        if row[0] not in dropped:
            conn.exec_driver_sql(
                "INSERT INTO contact_new (id, name, email, role, language, archived, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                tuple(row),
            )
    conn.exec_driver_sql("DROP TABLE contact")
    conn.exec_driver_sql("ALTER TABLE contact_new RENAME TO contact")

    # ---- documents: the client becomes optional -----------------------------
    sql = conn.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'document'"
    ).scalar_one()
    assert "client_id INTEGER NOT NULL" in sql, sql
    indexes = [
        r[0]
        for r in conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type = 'index' "
            "AND tbl_name = 'document' AND sql IS NOT NULL"
        )
    ]
    new_sql = sql.replace("client_id INTEGER NOT NULL", "client_id INTEGER", 1)
    new_sql = new_sql.replace('CREATE TABLE "document"', "CREATE TABLE document", 1)
    conn.exec_driver_sql("DROP TABLE document")
    conn.exec_driver_sql(new_sql)
    for index_sql in indexes:
        conn.exec_driver_sql(index_sql)

    # ---- put the rows back, then create the links ---------------------------
    _restore(conn, "document", documents)
    _restore(conn, "invoice", invoices)
    _restore(conn, "project_ref_sequence", sequences)

    _link_table("client_project", "client", "project")
    _link_table("client_contact", "client", "contact")
    _link_table("project_contact", "project", "contact")
    for table, pairs in (
        ("client_project", client_projects),
        ("client_contact", sorted(client_contacts)),
    ):
        for pair in pairs:
            conn.exec_driver_sql(f"INSERT INTO {table} VALUES (?, ?)", pair)


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
