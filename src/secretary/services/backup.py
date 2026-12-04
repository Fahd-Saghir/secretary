"""One-click backup of the database, archive and templates to a local folder.

Each backup is a new timestamped folder; old ones are never touched. A backup
is built under a ".partial" name and renamed only when complete, so a folder
without that suffix is always a whole backup.
"""

from __future__ import annotations

import datetime as dt
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from secretary.db.models import Setting
from secretary.db.session import data_dir

PREFIX = "secretary-backup-"
STAMP = "%Y%m%d-%H%M%S"
FOLDER_KEY = "backup.folder"
STALE_AFTER = dt.timedelta(days=14)
_COPIED_FOLDERS = ("archive", "templates")


def load_folder(session: Session) -> str:
    row = session.get(Setting, FOLDER_KEY)
    return row.value if row else ""


def save_folder(session: Session, folder: str) -> str:
    """Validate and remember the backup folder. Returns the cleaned path."""
    path = validate_folder(folder)
    row = session.get(Setting, FOLDER_KEY)
    if row is None:
        session.add(Setting(key=FOLDER_KEY, value=str(path)))
    else:
        row.value = str(path)
    session.flush()
    return str(path)


def validate_folder(folder: str, create: bool = True) -> Path:
    folder = (folder or "").strip().strip('"')
    if not folder:
        raise ValueError("Choose a backup folder.")
    path = Path(folder).expanduser()
    if not path.is_absolute():
        raise ValueError("Enter the full path, for example D:\\Backups.")
    resolved = path.resolve()
    if resolved == data_dir().resolve() or data_dir().resolve() in resolved.parents:
        raise ValueError(
            "The backup folder cannot be inside the program's data folder."
        )
    if create:
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise ValueError(f"That folder cannot be used: {e}") from None
    return path


def _free_name(folder: Path, now: dt.datetime) -> Path:
    base = f"{PREFIX}{now.strftime(STAMP)}"
    candidate, n = folder / base, 1
    while (
        candidate.exists() or candidate.with_name(candidate.name + ".partial").exists()
    ):
        n += 1
        candidate = folder / f"{base}-{n}"
    return candidate


def run_backup(
    engine: Engine, folder: str | Path, now: dt.datetime | None = None
) -> Path:
    """Copy the database (a consistent snapshot, even while the app is running),
    the archive and the templates. Raises ValueError with a readable message on
    failure and leaves nothing half-written behind."""
    folder = validate_folder(str(folder), create=False)
    if not folder.is_dir():
        raise ValueError(
            f"The backup folder {folder} was not found. Is the drive connected?"
        )
    final = _free_name(folder, now or dt.datetime.now())
    partial = final.with_name(final.name + ".partial")
    try:
        partial.mkdir()
        for name in _COPIED_FOLDERS:
            source_dir = data_dir() / name
            if source_dir.exists():
                shutil.copytree(source_dir, partial / name)
        # The database goes last, so every row in it has its files in the copy.
        with (
            closing(sqlite3.connect(engine.url.database)) as source,
            closing(sqlite3.connect(partial / "secretary.db")) as target,
        ):
            source.backup(target)
        os.replace(partial, final)  # the rename is what makes it a finished backup
    except shutil.Error as e:
        shutil.rmtree(partial, ignore_errors=True)
        failures = e.args[0] if e.args and isinstance(e.args[0], list) else [e]
        raise ValueError(
            f"The backup failed and was removed: {len(failures)} file(s) could "
            f"not be copied, the first was {failures[0][0]}."
            if isinstance(failures[0], tuple)
            else f"The backup failed and was removed: {e}"
        ) from None
    except (OSError, sqlite3.Error) as e:
        shutil.rmtree(partial, ignore_errors=True)
        raise ValueError(f"The backup failed and was removed: {e}") from None
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return final


def list_backups(folder: str | Path) -> list[Path]:
    """Finished backups in the folder, newest first."""
    path = Path(folder)
    if not path.is_dir():
        return []
    return sorted(
        (
            p
            for p in path.iterdir()
            if p.is_dir()
            and p.name.startswith(PREFIX)
            and not p.name.endswith(".partial")
        ),
        key=lambda p: p.name,
        reverse=True,
    )


def backup_time(backup: Path) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(backup.name[len(PREFIX) :][:15], STAMP)
    except ValueError:
        return None


def warning(session: Session, now: dt.datetime | None = None) -> str:
    """A short message if backups are not set up or are out of date, else ""."""
    folder = load_folder(session)
    if not folder:
        return "No backup folder is set. Choose one under Settings."
    if not Path(folder).is_dir():
        return f"The backup folder {folder} was not found. Is the drive connected?"
    now = now or dt.datetime.now()
    times = [t for t in map(backup_time, list_backups(folder)) if t]
    if not times:
        return "No backup has been made yet. Make one under Settings."
    if now - max(times) > STALE_AFTER:
        return f"The last backup was on {max(times):%d/%m/%Y}. Make a new one under Settings."
    return ""
