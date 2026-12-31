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
from secretary.services.times import uae_time

PREFIX = "secretary-backup-"
STAMP = "%Y%m%d-%H%M%S"
FOLDER_KEY = "backup.folder"
STALE_AFTER = dt.timedelta(days=14)
AUTO_AFTER = dt.timedelta(days=1)  # an automatic backup is made when the last is older
_COPIED_FOLDERS = ("archive", "templates")
_COPIED_FILES = ("cover_notes.json",)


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


def _unchanged(source: Path, old: Path) -> bool:
    a, b = source.stat(), old.stat()
    # 2 seconds: FAT drives keep file times only that precisely
    return a.st_size == b.st_size and abs(a.st_mtime_ns - b.st_mtime_ns) < 2 * 10**9


def _link_or_copy(previous_dir: Path | None, source_dir: Path):
    """A copy function for copytree. A file that is unchanged since the previous
    backup is hard-linked to that backup's copy, so a daily backup of a big
    archive takes almost no extra space (every backup is still complete, and
    deleting any one of them is safe). Falls back to a real copy anywhere
    links are not possible (USB sticks formatted as FAT, another drive)."""

    def copy(src, dst):
        if previous_dir is not None:
            old = previous_dir / Path(src).relative_to(source_dir)
            try:
                if _unchanged(Path(src), old):
                    os.link(old, dst)
                    return dst
            except OSError:
                pass  # no such file there, or links are not supported
        return shutil.copy2(src, dst)

    return copy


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
    previous = next(iter(list_backups(folder)), None)
    try:
        partial.mkdir()  # fails if another backup just took this name
    except OSError as e:
        raise ValueError(f"The backup could not be started: {e}") from None
    try:
        for name in _COPIED_FOLDERS:
            source_dir = data_dir() / name
            if source_dir.exists():
                shutil.copytree(
                    source_dir,
                    partial / name,
                    copy_function=_link_or_copy(
                        previous / name if previous else None, source_dir
                    ),
                )
        for name in _COPIED_FILES:
            if (data_dir() / name).exists():
                shutil.copy2(data_dir() / name, partial / name)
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
        # folder names hold the computer's own time; show it as UAE time
        last = uae_time(max(times).astimezone())
        return f"The last backup was on {last:%d/%m/%Y}. Make a new one under Settings."
    return ""


def is_due(session: Session, now: dt.datetime | None = None) -> bool:
    """True when a folder is set and reachable and the newest backup is over a
    day old (or there is none)."""
    folder = load_folder(session)
    if not folder or not Path(folder).is_dir():
        return False
    now = now or dt.datetime.now()
    times = [t for t in map(backup_time, list_backups(folder)) if t]
    return not times or now - max(times) > AUTO_AFTER


def run_if_due(
    engine: Engine, session: Session, now: dt.datetime | None = None
) -> Path | None:
    """Make a backup when is_due(). Returns its folder, or None when nothing was
    needed or it could not be done (an unplugged drive is shown by warning(),
    not raised)."""
    if not is_due(session, now):
        return None
    try:
        return run_backup(engine, load_folder(session), now)
    except ValueError:
        return None


def restore_backup(source: str | Path, now: dt.datetime | None = None) -> Path:
    """Put a backup back as the working data. The program must be closed. What is
    in the data folder now is moved (not deleted) into `before-restore-<time>`,
    and returned, so a wrong choice can be undone. Raises ValueError with a
    readable message; on failure the current data is put back."""
    source = Path(str(source).strip().strip('"'))
    if not (source / "secretary.db").is_file():
        raise ValueError(
            f"{source} is not a Secretary backup folder (secretary.db is missing)."
        )
    target = data_dir()
    if (
        source.resolve() == target.resolve()
        or target.resolve() in source.resolve().parents
    ):
        raise ValueError("Choose a backup folder, not the program's own data.")
    names = ("secretary.db", *_COPIED_FOLDERS, *_COPIED_FILES)
    keep = target / f"before-restore-{(now or dt.datetime.now()).strftime(STAMP)}"
    moved: list[str] = []
    copied: list[str] = []
    try:
        keep.mkdir()
        for name in names:
            if (target / name).exists():
                shutil.move(str(target / name), str(keep / name))
                moved.append(name)
        for name in names:
            if not (source / name).exists():
                continue
            copied.append(name)  # before copying: a half-copied folder is undone too
            if (source / name).is_dir():
                shutil.copytree(source / name, target / name)
            else:
                shutil.copy2(source / name, target / name)
    except OSError as e:
        for name in copied:  # undo: drop what was copied, put the old data back
            path = target / name
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            elif path.exists():
                path.unlink()
        for name in moved:
            if (keep / name).exists():
                shutil.move(str(keep / name), str(target / name))
        raise ValueError(
            f"The restore failed and nothing was changed (is the program still "
            f"open?): {e}"
        ) from None
    return keep
