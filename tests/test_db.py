from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from secretary.db.models import Base


def test_migrations_match_models(engine):
    """If this fails, create a new migration for the model change."""
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        assert compare_metadata(ctx, Base.metadata) == []


def test_foreign_keys_enforced(engine):
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
