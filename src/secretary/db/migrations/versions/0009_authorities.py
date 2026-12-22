"""authorities hold contacts

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-22

A letter is now addressed to an authority (name, address) and to one or more of
its contacts (title, optional name, optional email). Every old contact becomes
an authority with the same id that holds one contact, named after the old
contact; the client and project links move to the authority, and an archived
contact stays archived. Old documents are linked to the contacts their stored
addresses belong to. The contact language and the unique-email rule are gone.

The old `contact` table is rebuilt (SQLite cannot drop a unique column). The
steps are ordered so that no foreign key is ever broken in between.
"""

import json
import unicodedata

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

NAME_MAX = 200
# Arabic tatweel and vowel marks: they do not change which word it is.
_IGNORED_MARKS = frozenset(["ـ", "ٰ", *map(chr, range(0x064B, 0x0660))])


def _same_key(text: str) -> str:
    """A frozen copy of directory.same_key, so the names made here are ones a
    later edit of the authority will accept."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if c not in _IGNORED_MARKS)


def _unique_names(rows: list[tuple[int, str]]) -> dict[int, str]:
    """Authority names by id: the first of equal names keeps it, the next ones
    become "Name (2)", "Name (3)", ..."""
    taken: set[str] = set()
    names: dict[int, str] = {}
    for row_id, name in rows:
        new, number = name, 1
        while _same_key(new) in taken:
            number += 1
            suffix = f" ({number})"
            new = name[: NAME_MAX - len(suffix)] + suffix
        taken.add(_same_key(new))
        names[row_id] = new
    return names


def _link_table(name: str, left: str) -> None:
    op.create_table(
        name,
        sa.Column(f"{left}_id", sa.Integer(), sa.ForeignKey(f"{left}.id")),
        sa.Column("authority_id", sa.Integer(), sa.ForeignKey("authority.id")),
        sa.PrimaryKeyConstraint(f"{left}_id", "authority_id"),
    )


def _backfill_documents(conn, contact_by_email: dict[str, int]) -> None:
    pairs: list[tuple[int, int]] = []
    for doc_id, to_addresses in conn.exec_driver_sql(
        "SELECT id, to_addresses FROM document ORDER BY id"
    ).fetchall():
        found = [
            contact_by_email[a.strip().lower()]
            for a in json.loads(to_addresses)
            if a.strip().lower() in contact_by_email
        ]
        if found:
            conn.exec_driver_sql(
                "UPDATE document SET authority_id = ? WHERE id = ?",
                (found[0], doc_id),
            )
            pairs.extend((doc_id, c) for c in dict.fromkeys(found))
    for pair in pairs:
        conn.exec_driver_sql("INSERT INTO document_contact VALUES (?, ?)", pair)


def upgrade() -> None:
    conn = op.get_bind()

    # ---- read everything that will move ------------------------------------
    contacts = conn.exec_driver_sql(
        "SELECT id, name, email, role, archived, created_at FROM contact ORDER BY id"
    ).fetchall()
    client_links = conn.exec_driver_sql("SELECT * FROM client_contact").fetchall()
    project_links = conn.exec_driver_sql("SELECT * FROM project_contact").fetchall()

    # ---- one authority per old contact, with the same id ---------------------
    op.create_table(
        "authority",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    names = _unique_names([(c[0], c[1]) for c in contacts])
    for cid, _name, _email, _role, archived, created in contacts:
        conn.exec_driver_sql(
            "INSERT INTO authority (id, name, address, archived, created_at) "
            "VALUES (?, ?, '', ?, ?)",
            (cid, names[cid], archived, created),
        )

    # ---- links move from the contact to its authority ------------------------
    _link_table("client_authority", "client")
    _link_table("project_authority", "project")
    for table, links in (
        ("client_authority", client_links),
        ("project_authority", project_links),
    ):
        for left, contact_id in links:
            conn.exec_driver_sql(
                f"INSERT INTO {table} VALUES (?, ?)", (left, contact_id)
            )
    op.drop_table("client_contact")
    op.drop_table("project_contact")

    # ---- the contact table is rebuilt: it belongs to an authority now --------
    conn.exec_driver_sql(
        """CREATE TABLE contact_new (
            id INTEGER NOT NULL,
            authority_id INTEGER NOT NULL,
            name VARCHAR(200) NOT NULL,
            title VARCHAR(200) NOT NULL,
            email VARCHAR(320) NOT NULL,
            archived BOOLEAN NOT NULL,
            created_at DATETIME NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(authority_id) REFERENCES authority (id)
        )"""
    )
    for cid, name, email, role, archived, created in contacts:
        conn.exec_driver_sql(
            "INSERT INTO contact_new (id, authority_id, name, title, email, "
            "archived, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cid, cid, name, role.strip() or "Contact", email, archived, created),
        )
    conn.exec_driver_sql("DROP TABLE contact")
    conn.exec_driver_sql("ALTER TABLE contact_new RENAME TO contact")
    conn.exec_driver_sql(
        "CREATE INDEX ix_contact_authority_id ON contact (authority_id)"
    )

    # ---- documents know their authority and contacts -------------------------
    conn.exec_driver_sql(
        "ALTER TABLE document ADD COLUMN authority_id INTEGER REFERENCES authority(id)"
    )
    conn.exec_driver_sql(
        "CREATE INDEX ix_document_authority ON document (authority_id)"
    )
    op.create_table(
        "document_contact",
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("document.id")),
        sa.Column("contact_id", sa.Integer(), sa.ForeignKey("contact.id")),
        sa.PrimaryKeyConstraint("document_id", "contact_id"),
    )
    # Old emails were unique, so an address names one contact.
    _backfill_documents(conn, {c[2].strip().lower(): c[0] for c in contacts})


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
