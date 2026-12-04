import datetime as dt

import pytest

from secretary.services import backup


@pytest.fixture
def data(tmp_path, monkeypatch):
    (tmp_path / "out").mkdir()
    root = tmp_path / "data"
    (root / "archive" / "Acme").mkdir(parents=True)
    (root / "archive" / "Acme" / "a.pdf").write_bytes(b"pdf")
    (root / "templates").mkdir()
    (root / "templates" / "1.docx").write_bytes(b"docx")
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(root))
    return root


NOW = dt.datetime(2026, 12, 4, 10, 0, 0)


def test_backup_copies_everything(engine, data, tmp_path):
    made = backup.run_backup(engine, tmp_path / "out", now=NOW)
    assert made.name == "secretary-backup-20261204-100000"
    assert (made / "secretary.db").stat().st_size > 0
    assert (made / "archive" / "Acme" / "a.pdf").read_bytes() == b"pdf"
    assert (made / "templates" / "1.docx").read_bytes() == b"docx"
    assert backup.list_backups(tmp_path / "out") == [made]


def test_two_backups_in_one_second_do_not_collide(engine, data, tmp_path):
    first = backup.run_backup(engine, tmp_path / "out", now=NOW)
    second = backup.run_backup(engine, tmp_path / "out", now=NOW)
    assert first != second
    assert len(backup.list_backups(tmp_path / "out")) == 2


def test_failed_backup_leaves_nothing(engine, data, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(backup.shutil, "copytree", boom)
    with pytest.raises(ValueError, match="disk full"):
        backup.run_backup(engine, tmp_path / "out", now=NOW)
    assert list((tmp_path / "out").iterdir()) == []


def test_folder_must_be_absolute_and_outside_data(session, data, tmp_path):
    with pytest.raises(ValueError):
        backup.save_folder(session, "")
    with pytest.raises(ValueError, match="full path"):
        backup.save_folder(session, "relative\\dir")
    with pytest.raises(ValueError, match="inside"):
        backup.save_folder(session, str(data / "archive"))
    saved = backup.save_folder(session, f'"{tmp_path / "ok"}"')
    assert backup.load_folder(session) == saved


def test_missing_folder_is_not_created_or_called_unmade(
    engine, session, data, tmp_path
):
    gone = tmp_path / "usb"
    with pytest.raises(ValueError, match="not found"):
        backup.run_backup(engine, gone, now=NOW)
    assert not gone.exists()
    session.add(backup.Setting(key=backup.FOLDER_KEY, value=str(gone)))
    session.flush()
    assert "not found" in backup.warning(session, NOW)


def test_partial_folders_are_not_backups(tmp_path):
    (tmp_path / "secretary-backup-20261204-100000.partial").mkdir()
    (tmp_path / "other").mkdir()
    assert backup.list_backups(tmp_path) == []


def test_warning_states(session, data, tmp_path):
    assert "No backup folder" in backup.warning(session, NOW)
    folder = tmp_path / "out"
    backup.save_folder(session, str(folder))
    assert "No backup has been made" in backup.warning(session, NOW)
    (folder / "secretary-backup-20261201-090000").mkdir()
    assert backup.warning(session, NOW) == ""
    assert "last backup was on" in backup.warning(session, NOW + dt.timedelta(days=30))
