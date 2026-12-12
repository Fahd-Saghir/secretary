"""Engine, sessions and migrations."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _default_data_dir() -> Path:
    """`data` next to the program, wherever it is started from. Starting from
    another folder (a shortcut, a terminal) must never show an empty database."""
    root = Path(__file__).resolve().parents[3]
    if (root / "pyproject.toml").exists():  # running from the project folder
        return root / "data"
    return Path.cwd() / "data"


def data_dir() -> Path:
    """Where the database and archive live. Override with SECRETARY_DATA_DIR."""
    path = Path(os.environ.get("SECRETARY_DATA_DIR") or _default_data_dir())
    path.mkdir(parents=True, exist_ok=True)
    return path


def make_engine(db_path: Path | str | None = None) -> Engine:
    path = Path(db_path) if db_path else data_dir() / "secretary.db"
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    return engine


def alembic_config(connection) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.attributes["connection"] = connection
    return cfg


def _backup_before_upgrade(engine: Engine) -> None:
    """SQLite cannot roll back a half-finished schema change, so keep a copy of
    an existing database before migrating it."""
    path = engine.url.database
    if not path or not Path(path).exists():
        return
    with engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_revision()
    head = ScriptDirectory.from_config(alembic_config(None)).get_current_head()
    backup = Path(f"{path}.before-{head}.bak")
    # Never overwrite an earlier backup: after a failed attempt the database
    # may already be damaged, and the first copy is the good one.
    if current is not None and current != head and not backup.exists():
        shutil.copy2(path, backup)


def init_db(engine: Engine) -> None:
    """Bring the database schema up to date."""
    _backup_before_upgrade(engine)
    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "head")


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    """Commit on success, roll back on error."""
    session = sessionmaker(engine, expire_on_commit=False)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
