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
