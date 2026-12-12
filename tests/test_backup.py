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


def test_cover_notes_are_backed_up(engine, data, tmp_path):
    (data / "cover_notes.json").write_text('{"en": "Hello"}', encoding="utf-8")
    made = backup.run_backup(engine, tmp_path / "out", now=NOW)
    assert (made / "cover_notes.json").read_text(encoding="utf-8") == '{"en": "Hello"}'


def test_unchanged_files_are_shared_with_the_previous_backup(engine, data, tmp_path):
    first = backup.run_backup(engine, tmp_path / "out", now=NOW)
    (data / "archive" / "Acme" / "new.pdf").write_bytes(b"new")
    second = backup.run_backup(engine, tmp_path / "out", now=NOW + dt.timedelta(days=1))
    old = "archive/Acme/a.pdf"
    assert (second / old).read_bytes() == b"pdf"
    assert (second / "archive" / "Acme" / "new.pdf").read_bytes() == b"new"
    assert not (first / "archive" / "Acme" / "new.pdf").exists()
    try:
        linked = (first / old).samefile(second / old)
    except OSError:
        linked = False
    assert linked or (second / old).stat().st_size == 3  # links need NTFS or ext4


def test_changed_file_is_copied_not_shared(engine, data, tmp_path):
    first = backup.run_backup(engine, tmp_path / "out", now=NOW)
    (data / "templates" / "1.docx").write_bytes(b"a different letter")
    second = backup.run_backup(engine, tmp_path / "out", now=NOW + dt.timedelta(days=1))
    assert (first / "templates" / "1.docx").read_bytes() == b"docx"
    assert (second / "templates" / "1.docx").read_bytes() == b"a different letter"


def test_run_if_due(engine, session, data, tmp_path):
    assert backup.run_if_due(engine, session, now=NOW) is None  # no folder set
    backup.save_folder(session, str(tmp_path / "out"))
    first = backup.run_if_due(engine, session, now=NOW)
    assert first is not None and first.is_dir()
    soon = NOW + dt.timedelta(hours=5)
    assert backup.run_if_due(engine, session, now=soon) is None  # made today
    later = NOW + dt.timedelta(days=1, minutes=1)
    assert backup.run_if_due(engine, session, now=later) is not None


def test_run_if_due_does_not_raise_when_the_drive_is_missing(
    engine, session, data, tmp_path
):
    backup.save_folder(session, str(tmp_path / "usb"))
    (tmp_path / "usb").rmdir()
    assert backup.run_if_due(engine, session, now=NOW) is None


def test_restore_puts_the_backup_back_and_keeps_the_old_data(engine, data, tmp_path):
    made = backup.run_backup(engine, tmp_path / "out", now=NOW)
    (data / "archive" / "Acme" / "a.pdf").write_bytes(b"changed after the backup")
    (data / "archive" / "Acme" / "extra.pdf").write_bytes(b"x")
    engine.dispose()
    kept = backup.restore_backup(made, now=NOW)
    assert (data / "archive" / "Acme" / "a.pdf").read_bytes() == b"pdf"
    assert not (data / "archive" / "Acme" / "extra.pdf").exists()
    assert (kept / "archive" / "Acme" / "extra.pdf").exists()  # nothing was deleted
    assert (data / "secretary.db").stat().st_size > 0
    assert (made / "archive" / "Acme" / "a.pdf").exists()  # the backup is untouched


def test_restore_rejects_a_folder_that_is_not_a_backup(data, tmp_path):
    with pytest.raises(ValueError, match="not a Secretary backup"):
        backup.restore_backup(tmp_path / "out")
    assert (data / "archive" / "Acme" / "a.pdf").exists()


def test_failed_restore_leaves_the_current_data_in_place(
    engine, data, tmp_path, monkeypatch
):
    made = backup.run_backup(engine, tmp_path / "out", now=NOW)
    engine.dispose()
    real = backup.shutil.copytree

    def fail_on_archive(src, dst, *a, **k):
        if str(dst).endswith("archive"):
            raise OSError("disk full")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(backup.shutil, "copytree", fail_on_archive)
    with pytest.raises(ValueError, match="nothing was changed"):
        backup.restore_backup(made, now=NOW)
    assert (data / "archive" / "Acme" / "a.pdf").read_bytes() == b"pdf"
    assert (data / "templates" / "1.docx").exists()


def test_a_second_backup_with_the_same_name_does_not_delete_the_first(
    engine, data, tmp_path, monkeypatch
):
    out = tmp_path / "out"
    first = backup.run_backup(engine, out, now=NOW)
    partial = first.with_name(first.name + ".partial")
    partial.mkdir()  # another backup is in progress under this very name
    (partial / "marker").write_text("mine")
    monkeypatch.setattr(backup, "_free_name", lambda folder, now: first)
    with pytest.raises(ValueError, match="could not be started"):
        backup.run_backup(engine, out, now=NOW)
    assert (partial / "marker").read_text() == "mine"  # not cleaned up by the loser


def test_failed_restore_also_removes_files_that_did_not_exist_before(
    engine, data, tmp_path, monkeypatch
):
    made = backup.run_backup(engine, tmp_path / "out", now=NOW)
    (made / "cover_notes.json").write_text("{}", encoding="utf-8")
    engine.dispose()
    real = backup.shutil.copytree

    def fail_on_templates(src, dst, *a, **k):
        if str(dst).endswith("templates"):
            raise OSError("locked")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(backup.shutil, "copytree", fail_on_templates)
    with pytest.raises(ValueError, match="nothing was changed"):
        backup.restore_backup(made, now=NOW)
    assert not (data / "cover_notes.json").exists()
    assert (data / "archive" / "Acme" / "a.pdf").exists()
