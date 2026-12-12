from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from secretary.db.models import Base
from secretary.db.session import data_dir


def test_migrations_match_models(engine):
    """If this fails, create a new migration for the model change."""
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        assert compare_metadata(ctx, Base.metadata) == []


def test_foreign_keys_enforced(engine):
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_default_data_dir_does_not_depend_on_the_working_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("SECRETARY_DATA_DIR", raising=False)
    here = data_dir()
    monkeypatch.chdir(tmp_path)
    assert data_dir() == here
    assert here.name == "data" and (here.parent / "pyproject.toml").exists()
