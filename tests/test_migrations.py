from alembic import command
from sqlalchemy import text

from secretary.db import make_engine
from secretary.db.session import _backup_before_upgrade, alembic_config, init_db


def test_upgrade_0002_keeps_existing_project_fields(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0001")
        conn.execute(
            text(
                "INSERT INTO custom_field_def (scope, key, label, field_type, "
                'required, "default", options, position) '
                "VALUES ('project', 'site', 'Site', 'text', 0, '', '[]', 0)"
            )
        )
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "head")

    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT scope, owner_id, key, label FROM custom_field_def")
        ).one()
        assert tuple(row) == ("project", 0, "site", "Site")
        tables = {
            r[0]
            for r in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            )
        }
        assert {"message_type", "message_template"} <= tables
    engine.dispose()


def test_init_db_backs_up_an_old_database_but_not_a_new_one(tmp_path):
    path = tmp_path / "s.db"
    engine = make_engine(path)
    init_db(engine)  # fresh database: nothing to protect
    assert not list(tmp_path.glob("*.bak"))
    engine.dispose()

    old = make_engine(tmp_path / "old.db")
    with old.begin() as conn:
        command.upgrade(alembic_config(conn), "0001")
    init_db(old)
    (backup,) = tmp_path.glob("old.db.before-*.bak")

    # A second attempt (e.g. after a failed migration) must keep the first copy.
    backup.write_bytes(b"first backup")
    with old.begin() as conn:
        command.stamp(alembic_config(conn), "0001")
    _backup_before_upgrade(old)
    assert backup.read_bytes() == b"first backup"

    old.dispose()


def test_upgrade_0005_keeps_data_and_drops_old_columns(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0004")
        conn.execute(
            text(
                "INSERT INTO client (id, name, abbreviation, notes, archived, "
                "created_at) VALUES (1, 'Acme', 'ACME', 'n', 0, '2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO message_type (id, name, category, body_mode, "
                "tracked_as_invoice, amount_field_key, due_date_field_key, "
                "default_cc, ref_format, ref_scope, archived, created_at) "
                "VALUES (1, 'Invoice', 'invoice', 'fixed', 1, 'amount', 'due', "
                "'a@x.com', '{seq}', 'continuous', 0, '2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO message_template (id, message_type_id, language, "
                "is_primary, template_file, subject_template, body_template) "
                "VALUES (1, 1, 'en', 1, 'old.docx', 'Subj', 'Body')"
            )
        )
        for scope, owner, key in (
            ("message_type", 1, "amount"),
            ("project", 0, "site"),
        ):
            conn.execute(
                text(
                    "INSERT INTO custom_field_def (scope, owner_id, key, label, "
                    'field_type, required, "default", options, position) '
                    f"VALUES ('{scope}', {owner}, '{key}', '{key}', 'text', 0, '', "
                    "'[]', 0)"
                )
            )
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0011")

    with engine.connect() as conn:
        columns = {
            table: {r[1] for r in conn.execute(text(f"PRAGMA table_info({table})"))}
            for table in ("message_type", "message_template", "client")
        }
        assert not columns["message_type"] & {
            "category",
            "body_mode",
            "amount_field_key",
            "due_date_field_key",
        }
        assert "template_file" not in columns["message_template"]
        assert "address" in columns["client"]

        mt = conn.execute(
            text(
                "SELECT name, tracked_as_invoice, default_cc, ref_format, ref_scope "
                "FROM message_type"
            )
        ).one()
        assert tuple(mt) == ("Invoice", 1, "a@x.com", "{seq}", "continuous")
        tpl = conn.execute(
            text(
                "SELECT language, subject_template, body_template FROM message_template"
            )
        ).one()
        assert tuple(tpl) == ("en", "Subj", "Body")
        assert conn.execute(text("SELECT address FROM client")).scalar_one() == ""
        # only the message-type field definitions are removed
        assert conn.execute(text("SELECT scope, key FROM custom_field_def")).all() == [
            ("project", "site")
        ]
    engine.dispose()


def test_upgrade_0006_adds_project_counter_and_official_flag(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0005")
        conn.execute(
            text(
                "INSERT INTO client (id, name, abbreviation, notes, address, archived,"
                " created_at) VALUES (1, 'Acme', 'ACME', '', '', 0, '2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO message_type (id, name, tracked_as_invoice, default_cc, "
                "ref_format, ref_scope, archived, created_at) "
                "VALUES (1, 'NOC', 0, '', '', 'continuous', 0, '2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO project (id, client_id, name, code, notes, status, "
                "custom_values, archived, created_at) "
                "VALUES (1, 1, 'Tower', 'R18', '', 'active', '{}', 0, '2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO document (id, ref, message_type_id, client_id, "
                "project_id, language, doc_date, params, subject, body, "
                "to_addresses, cc_addresses, bcc_address, status, error, docx_file, "
                "pdf_file, created_at) VALUES (1, '01-0001', 1, 1, 1, 'en', "
                "'2026-01-01', '{}', '', '', '[]', '[]', '', 'sent', '', '', '', "
                "'2026-01-01')"
            )
        )
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT official FROM document")).scalar() == 1
        assert (
            conn.execute(text("SELECT count(*) FROM project_ref_sequence")).scalar()
            == 0
        )

    engine.dispose()


def test_upgrade_0007_makes_links_optional_and_keeps_everything(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0006")
        for cid, name in ((1, "Acme"), (2, "Beta")):
            conn.execute(
                text(
                    "INSERT INTO client (id, name, abbreviation, notes, address, "
                    f"archived, created_at) VALUES ({cid}, '{name}', '', '', '', 0, "
                    "'2026-01-01')"
                )
            )
        conn.execute(
            text(
                "INSERT INTO message_type (id, name, tracked_as_invoice, default_cc, "
                "ref_format, ref_scope, archived, created_at) "
                "VALUES (1, 'NOC', 0, '', '', 'continuous', 0, '2026-01-01')"
            )
        )
        # the same project name and the same contact email under two clients
        for pid, cid in ((1, 1), (2, 2)):
            conn.execute(
                text(
                    "INSERT INTO project (id, client_id, name, code, notes, status, "
                    f"custom_values, archived, created_at) VALUES ({pid}, {cid}, "
                    f"'Tower', 'R{pid}', '', 'active', '{{}}', 0, '2026-01-01')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO contact (id, client_id, name, email, role, language, "
                    f"archived, created_at) VALUES ({pid}, {cid}, 'Sam', "
                    "'Sam@X.com', '', '', 0, '2026-01-01')"
                )
            )
        conn.execute(
            text(
                "INSERT INTO document (id, ref, message_type_id, client_id, "
                "project_id, language, doc_date, params, subject, body, "
                "to_addresses, cc_addresses, bcc_address, official, status, error, "
                "docx_file, pdf_file, created_at) VALUES (1, 'SRM/R2/001', 1, 2, 2, "
                "'en', '2026-01-01', '{}', '', '', '[]', '[]', '', 1, 'sent', '', "
                "'', '', '2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO invoice (id, document_id, amount, created_at) "
                "VALUES (1, 1, '5', '2026-01-01')"
            )
        )
        conn.execute(text("INSERT INTO project_ref_sequence VALUES (2, 1)"))
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0008")  # its link tables go in 0009

    with engine.connect() as conn:
        names = [
            r[0] for r in conn.execute(text("SELECT name FROM project ORDER BY id"))
        ]
        assert names == ["Tower", "Tower (Beta)"]
        assert conn.execute(text("SELECT count(*) FROM contact")).scalar() == 1
        assert conn.execute(text("SELECT email FROM contact")).scalar() == "sam@x.com"
        assert [
            tuple(r)
            for r in conn.execute(
                text("SELECT client_id, project_id FROM client_project ORDER BY 1")
            )
        ] == [(1, 1), (2, 2)]
        assert [
            tuple(r)
            for r in conn.execute(
                text("SELECT client_id, contact_id FROM client_contact ORDER BY 1")
            )
        ] == [(1, 1), (2, 1)]
        assert [
            tuple(r) for r in conn.execute(text("SELECT ref, client_id FROM document"))
        ] == [("SRM/R2/001", 2)]
        assert conn.execute(text("SELECT count(*) FROM invoice")).scalar() == 1
        assert [
            tuple(r)
            for r in conn.execute(
                text("SELECT project_id, last_value FROM project_ref_sequence")
            )
        ] == [(2, 1)]
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    # a document may now be saved without a client
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO document (id, ref, message_type_id, client_id, "
                "project_id, language, doc_date, params, subject, body, "
                "to_addresses, cc_addresses, bcc_address, official, status, error, "
                "docx_file, pdf_file, created_at) VALUES (2, 'X', 1, NULL, 1, "
                "'en', '2026-01-01', '{}', '', '', '[]', '[]', '', 1, 'sent', '', "
                "'', '', '2026-01-01')"
            )
        )
    engine.dispose()


def _insert(conn, sql: str) -> None:
    conn.execute(text(sql))


def _old_database(engine) -> None:
    """A database at 0008 with two same-named contacts, links and a letter."""
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0008")
        _insert(
            conn,
            "INSERT INTO client (id, name, abbreviation, notes, address, archived, "
            "created_at) VALUES (1, 'Acme', '', '', '', 0, '2026-01-01')",
        )
        _insert(
            conn,
            "INSERT INTO project (id, name, code, notes, status, custom_values, "
            "archived, created_at) VALUES (1, 'Tower', 'R1', '', 'active', '{}', 0, "
            "'2026-01-01')",
        )
        for cid, email, role, archived in (
            (1, "sam@example.com", "Engineer", 0),
            (2, "other@example.com", " ", 1),
        ):
            _insert(
                conn,
                "INSERT INTO contact (id, name, email, role, language, archived, "
                f"created_at) VALUES ({cid}, 'Sam Carter', '{email}', '{role}', "
                f"'en', {archived}, '2026-01-01')",
            )
        _insert(conn, "INSERT INTO client_contact VALUES (1, 1)")
        _insert(conn, "INSERT INTO project_contact VALUES (1, 1)")
        _insert(
            conn,
            "INSERT INTO message_type (id, name, tracked_as_invoice, default_cc, "
            "ref_format, ref_scope, archived, created_at) "
            "VALUES (1, 'NOC', 0, '', '', 'continuous', 0, '2026-01-01')",
        )
        _insert(
            conn,
            "INSERT INTO document (id, ref, message_type_id, client_id, project_id, "
            "language, doc_date, params, subject, body, to_addresses, cc_addresses, "
            "bcc_address, official, status, error, docx_file, pdf_file, created_at) "
            "VALUES (1, 'SRM/R1/001', 1, 1, 1, 'en', '2026-01-01', '{}', '', '', "
            "'[\"Sam@Example.com\", \"gone@example.com\"]', '[]', '', 1, 'sent', "
            "'', '', '', '2026-01-01')",
        )


def test_upgrade_0009_turns_contacts_into_authorities(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    _old_database(engine)
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0011")

    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, name, address, archived FROM authority ORDER BY id")
        ).all()
        assert [tuple(r) for r in rows] == [
            (1, "Sam Carter", "", 0),
            (2, "Sam Carter (2)", "", 1),
        ]
        contacts = conn.execute(
            text(
                "SELECT id, authority_id, name, title, email, archived "
                "FROM contact ORDER BY id"
            )
        ).all()
        assert [tuple(r) for r in contacts] == [
            (1, 1, "Sam Carter", "Engineer", "sam@example.com", 0),
            (2, 2, "Sam Carter", "Contact", "other@example.com", 1),
        ]
        links = {
            name: conn.execute(text(f"SELECT * FROM {name}")).all()
            for name in ("client_authority", "project_authority")
        }
        assert [tuple(r) for r in links["client_authority"]] == [(1, 1)]
        assert [tuple(r) for r in links["project_authority"]] == [(1, 1)]
        tables = {
            r[0]
            for r in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            )
        }
        assert not tables & {"client_contact", "project_contact"}
        document = conn.execute(
            text("SELECT authority_id, to_addresses FROM document")
        ).one()
        assert document[0] == 1
        assert "gone@example.com" in document[1]  # the stored addresses stay as sent
        assert conn.execute(text("SELECT * FROM document_contact")).all() == [(1, 1)]
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    engine.dispose()


def test_upgrade_0009_cuts_a_long_name_to_fit_the_suffix(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    long_name = "x" * 200
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0008")
        for cid in (1, 2):
            _insert(
                conn,
                "INSERT INTO contact (id, name, email, role, language, archived, "
                f"created_at) VALUES ({cid}, '{long_name}', 'a{cid}@x.com', '', '', "
                "0, '2026-01-01')",
            )
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0012")
    with engine.connect() as conn:
        names = [
            r[0] for r in conn.execute(text("SELECT name FROM authority ORDER BY id"))
        ]
    assert names == [long_name, "x" * 196 + " (2)"]
    engine.dispose()


def test_upgrade_0009_on_an_empty_database(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0008")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0011")
    with engine.connect() as conn:
        tables = {
            r[0]
            for r in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            )
        }
        assert {"authority", "document_contact", "client_authority"} <= tables
        assert conn.execute(text("SELECT count(*) FROM authority")).scalar() == 0
    engine.dispose()


def test_upgrade_0009_blank_roles_arabic_names_and_archive_flags(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    rows = [
        (1, "Sam Carter", "Engineer", 0),
        (2, "Sam Carter", "", 1),
        (3, "Sam Carter", "   ", 0),
        (4, "سام", "مهندس", 0),
    ]
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0008")
        for cid, name, role, archived in rows:
            _insert(
                conn,
                "INSERT INTO contact (id, name, email, role, language, archived, "
                f"created_at) VALUES ({cid}, '{name}', 's{cid}@x.com', '{role}', "
                f"'en', {archived}, '2026-01-01')",
            )
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0012")
    with engine.connect() as conn:
        authorities = conn.execute(
            text("SELECT name, archived FROM authority ORDER BY id")
        ).all()
        titles = [
            r[0] for r in conn.execute(text("SELECT title FROM contact ORDER BY id"))
        ]
    assert [tuple(r) for r in authorities] == [
        ("Sam Carter", 0),
        ("Sam Carter (2)", 1),
        ("Sam Carter (3)", 0),
        ("سام", 0),
    ]
    assert titles == ["Engineer", "Contact", "Contact", "مهندس"]
    engine.dispose()
