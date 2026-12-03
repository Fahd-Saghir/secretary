from alembic import command
from sqlalchemy import text

from secretary.db import make_engine
from secretary.db.session import alembic_config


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
