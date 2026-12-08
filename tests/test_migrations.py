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
        command.upgrade(alembic_config(conn), "head")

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
