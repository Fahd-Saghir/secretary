"""Tests for "recipient engineer, UAE time, simpler New dialogs"
(docs/features/recipient-engineer-uae-time).

No test here needs Microsoft Word: letters are HTML with a fake PDF engine, or
Word letters with a fake converter.
"""

import datetime as dt
import io
from pathlib import Path

import pytest
import streamlit as st
from alembic import command
from docx import Document as WordDocument
from openpyxl import Workbook, load_workbook
from sqlalchemy import inspect, select, text
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import CustomFieldDef, DocumentFile, Recipient
from secretary.db.session import alembic_config
from secretary.services import (
    archive,
    backup,
    cover,
    directory,
    documents,
    sending,
    transfer,
    uploads,
    variables,
)
from secretary.services import message_types as mts
from secretary.services.times import UAE, uae_time

PAGES = Path(secretary.ui.__file__).parent / "pages"
TODAY = dt.date(2026, 12, 4)
HTML_LETTER = (
    b"<html><body><p>{{ ref }}</p><div>{{ recipient }}</div>"
    b"<div>[{{ recipient.engineer }}]</div><div>{{ body }}</div></body></html>"
)
PDF = b"%PDF-1.4\n%fake\n"


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


@pytest.fixture
def engine(data):
    """The database the pages use too, so a test can fill it through `session`."""
    engine = make_engine()
    init_db(engine)
    yield engine
    engine.dispose()


def _fake_pdf(monkeypatch):
    monkeypatch.setattr(documents, "html_pdf_available", lambda: True)
    monkeypatch.setattr(
        documents,
        "html_to_pdf",
        lambda html, pdf: (Path(pdf).write_bytes(b"%PDF"), Path(pdf))[1],
    )


def _fake_word(monkeypatch):
    monkeypatch.setattr(documents, "word_available", lambda: True)
    monkeypatch.setattr(
        documents,
        "convert_to_pdf",
        lambda docx, pdf, timeout=0: (Path(pdf).write_bytes(b"%PDF"), Path(pdf))[1],
    )


def _word_letter(*paragraphs: str) -> bytes:
    letter = WordDocument()
    for paragraph in ("{{ body }}", *paragraphs):
        letter.add_paragraph(paragraph)
    buffer = io.BytesIO()
    letter.save(buffer)
    return buffer.getvalue()


def _word_text(path) -> str:
    return "\n".join(p.text for p in WordDocument(str(path)).paragraphs[1:])


@pytest.fixture
def world(session, monkeypatch):
    """A project, a recipient with an engineer and a message type."""
    _fake_pdf(monkeypatch)
    mts.store_letter_template("en", HTML_LETTER, "html")
    project = directory.create_project(session, "Tower", "R18")
    recipient = directory.create_recipient(
        session, "SEWA", "PO Box 1\nSharjah", "Sam Carter"
    )
    mt = mts.create_message_type(session, "NOC", "en")
    mts.update_template_texts(
        session,
        mt.templates[0],
        "NOC {{ project.name }}",
        "Dear {{ recipient.engineer }}",
    )
    session.commit()
    draft = sending.Draft(
        project=project,
        message_type=mt,
        language="en",
        date=TODAY,
        recipient=recipient,
        send_email=False,
    )
    return type(
        "W", (), {"project": project, "mt": mt, "recipient": recipient, "draft": draft}
    )


def _page(name, tab=None, **state):
    at = AppTest.from_file(str(PAGES / name), default_timeout=60)
    if tab:
        at.session_state["directory_page_tab"] = tab
    for key, value in state.items():
        at.session_state[key] = value
    return at.run()


def _reload(kind):
    engine = make_engine()
    with session_scope(engine) as s:
        records = (
            directory.list_recipients(s, include_archived=True)
            if kind == "recipient"
            else directory.list_projects(s, include_archived=True)
        )
        for record in records:
            s.expunge(record)
    engine.dispose()
    return records


# ---- R1: UAE time -----------------------------------------------------------------


def test_r1_ten_utc_is_fourteen_uae_time():
    assert uae_time(dt.datetime(2026, 1, 2, 10, 0)) == dt.datetime(2026, 1, 2, 14, 0)


def test_r1_late_evening_utc_moves_to_the_next_day():
    assert uae_time(dt.datetime(2026, 12, 31, 21, 0)) == dt.datetime(2027, 1, 1, 1, 0)


def test_r1_an_aware_value_in_another_zone_converts_correctly():
    new_york = dt.timezone(dt.timedelta(hours=-5))
    value = dt.datetime(2026, 1, 2, 5, 0, tzinfo=new_york)  # 10:00 UTC
    assert uae_time(value) == dt.datetime(2026, 1, 2, 14, 0)


def test_r1_the_result_has_no_time_zone_and_the_zone_is_fixed():
    assert uae_time(dt.datetime(2026, 7, 1, 10, 0)).tzinfo is None
    assert UAE.utcoffset(None) == dt.timedelta(hours=4)  # no daylight saving


def _letter(session, world):
    session.commit()
    return sending.send(session, world.draft)


def _set_created(session, doc, when):
    session.execute(
        text("UPDATE document SET created_at = :w WHERE id = :i"),
        {"w": when, "i": doc.id},
    )
    session.commit()


def test_r1_the_send_log_shows_uae_time_and_stores_utc(session, world):
    doc = _letter(session, world)
    _set_created(session, doc, "2026-01-02 21:00:00")
    table = _page("send_log.py").dataframe[0].value
    assert table.iloc[0]["When"] == "2026-01-03 01:00"
    stored = session.execute(
        text("SELECT created_at FROM document WHERE id = :i"), {"i": doc.id}
    ).scalar()
    assert str(stored).startswith("2026-01-02 21:00")


@pytest.mark.parametrize("page", ["send_log.py", "timeline.py"])
def test_r1_an_upload_time_is_shown_in_uae_time(session, world, page):
    doc = _letter(session, world)
    uploads.add_upload(session, doc, "scan.pdf", PDF)
    session.execute(
        text("UPDATE document_file SET uploaded_at = '2026-01-02 10:00:00'"),
    )
    session.commit()
    at = _page(page)
    assert any(t.value.endswith("02/01/2026 14:00)") for t in at.get("text"))
    stored = session.scalars(select(DocumentFile.uploaded_at)).one()
    assert stored == dt.datetime(2026, 1, 2, 10, 0)


def test_r1_the_timeline_date_column_is_not_shifted(session, world):
    _letter(session, world)
    table = _page("timeline.py").dataframe[0].value
    assert table.iloc[0]["Date"] == TODAY


def _backups_page(tmp_path, folder_name):
    folder = tmp_path / "backups"
    (folder / folder_name).mkdir(parents=True)
    engine = make_engine()
    with session_scope(engine) as s:
        backup.save_folder(s, str(folder))
    engine.dispose()
    return _page("settings.py")


def test_r1_last_backup_is_shown_as_uae_time_from_the_computers_own_time(
    engine, tmp_path
):
    at = _backups_page(tmp_path, "secretary-backup-20260102-100000")
    local = dt.datetime(2026, 1, 2, 10, 0, 0)
    assert any(
        f"**Last backup:** {uae_time(local.astimezone())}" in m.value
        for m in at.markdown
    )


def test_r1_a_backup_folder_with_an_unreadable_time_shows_its_name(engine, tmp_path):
    at = _backups_page(tmp_path, "secretary-backup-nonsense")
    assert any(
        "**Last backup:** secretary-backup-nonsense" in m.value for m in at.markdown
    )


def test_r1_the_stale_backup_warning_names_the_uae_date_and_is_due_is_unchanged(
    session, tmp_path
):
    folder = tmp_path / "backups"
    (folder / "secretary-backup-20251220-233000").mkdir(parents=True)
    backup.save_folder(session, str(folder))
    local = dt.datetime(2025, 12, 20, 23, 30)
    expected = uae_time(local.astimezone()).strftime("%d/%m/%Y")
    message = backup.warning(session, now=dt.datetime(2026, 1, 20))
    assert f"The last backup was on {expected}." in message
    assert backup.is_due(session, now=dt.datetime(2025, 12, 21, 23, 29)) is False
    assert backup.is_due(session, now=dt.datetime(2025, 12, 21, 23, 31)) is True


# ---- R2: no linking in the app ----------------------------------------------------


def test_r2_the_new_dialogs_and_edit_forms_have_no_pickers_or_link_columns(session):
    project = directory.create_project(session, "Tower", "R18")
    recipient = directory.create_recipient(session, "SEWA")
    directory.set_links(recipient, projects=[project])
    session.commit()
    for tab, new_button, pick, other in (
        ("Projects", "add_project", "edit_pick_project_0_False", "Recipients"),
        ("Recipients", "add_recipient", "edit_pick_recipient_0_False", "Projects"),
    ):
        at = _page("directory.py", tab)
        assert other not in at.dataframe[0].value.columns
        at.button(key=new_button).click().run()
        assert not at.exception and not at.multiselect
        at = _page("directory.py", tab, **{pick: 1})
        assert not at.exception and not at.multiselect


def test_r2_a_project_can_be_added_without_choosing_recipients(session):
    session.commit()
    at = _page("directory.py", "Projects")
    at.button(key="add_project").click().run()
    next(t for t in at.text_input if t.label == "Project name").input("Bridge")
    next(b for b in at.button if b.label == "Add project").click().run()
    assert not at.exception and not at.error
    assert [p.name for p in _reload("project")] == ["Bridge"]


def test_r2_saving_keeps_the_stored_links(session):
    project = directory.create_project(session, "Tower", "R18")
    recipient = directory.create_recipient(session, "SEWA")
    directory.set_links(recipient, projects=[project])
    session.commit()
    at = _page("directory.py", "Projects", edit_pick_project_0_False=1)
    next(b for b in at.button if b.label == "Save project").click().run()
    assert not at.exception and not at.error
    at = _page("directory.py", "Recipients", edit_pick_recipient_0_False=1)
    next(b for b in at.button if b.label == "Save recipient").click().run()
    assert not at.exception and not at.error
    session.expire_all()
    assert [p.name for p in recipient.projects] == ["Tower"]
    assert [r.name for r in project.recipients] == ["SEWA"]


def test_r2_excel_still_writes_and_adds_links(session):
    project = directory.create_project(session, "Tower", "R18")
    recipient = directory.create_recipient(session, "SEWA")
    directory.set_links(recipient, projects=[project])
    book = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    assert [c.value for c in book["Recipients"][2]] == ["SEWA", None, None, "Tower"]
    directory.create_project(session, "Mall")
    data = _workbook(
        {"Recipients": [["Name", "Projects"], ["SEWA", "Mall"]]},
    )
    assert transfer.import_workbook(session, data).ok
    assert sorted(p.name for p in recipient.projects) == ["Mall", "Tower"]


# ---- R3: the recipient's engineer --------------------------------------------------


def test_r3_the_dialog_adds_an_engineer_and_the_edit_form_shows_and_changes_it(session):
    session.commit()
    at = _page("directory.py", "Recipients")
    at.button(key="add_recipient").click().run()
    next(t for t in at.text_input if t.label == "Recipient name").input("SEWA")
    next(t for t in at.text_input if t.label == "Engineer name").input("Sam Carter")
    next(b for b in at.button if b.label == "Add recipient").click().run()
    assert not at.exception and not at.error
    assert [r.engineer for r in _reload("recipient")] == ["Sam Carter"]
    at = _page("directory.py", "Recipients", edit_pick_recipient_0_False=1)
    engineer = next(t for t in at.text_input if t.label == "Engineer name")
    assert engineer.value == "Sam Carter"
    engineer.input("Lee Hart")
    next(b for b in at.button if b.label == "Save recipient").click().run()
    assert [r.engineer for r in _reload("recipient")] == ["Lee Hart"]
    at = _page("directory.py", "Recipients", edit_pick_recipient_0_False=1)
    next(t for t in at.text_input if t.label == "Engineer name").input("")
    next(b for b in at.button if b.label == "Save recipient").click().run()
    assert [r.engineer for r in _reload("recipient")] == [""]


def test_r3_an_engineer_name_of_201_characters_is_refused_with_nothing_saved(session):
    with pytest.raises(ValueError, match="Engineer name must be at most 200"):
        directory.create_recipient(session, "Long", "", "x" * 201)
    assert directory.list_recipients(session, include_archived=True) == []
    recipient = directory.create_recipient(session, "Ok", "", "x" * 200)
    with pytest.raises(ValueError, match="Engineer name must be at most 200"):
        directory.update_recipient(session, recipient, "Renamed", "New", "x" * 201)
    assert (recipient.name, recipient.address, len(recipient.engineer)) == (
        "Ok",
        "",
        200,
    )


def test_r3_the_form_refuses_a_long_engineer_name_with_a_message(session):
    directory.create_recipient(session, "SEWA", "", "Sam")
    session.commit()
    at = _page("directory.py", "Recipients", edit_pick_recipient_0_False=1)
    next(t for t in at.text_input if t.label == "Engineer name").input("x" * 201)
    next(b for b in at.button if b.label == "Save recipient").click().run()
    assert any("Engineer name must be at most 200" in e.value for e in at.error)
    assert [r.engineer for r in _reload("recipient")] == ["Sam"]


def test_r3_update_without_an_engineer_keeps_it_and_spaces_are_stripped(session):
    recipient = directory.create_recipient(session, "SEWA", "", "  Sam Carter  ")
    assert recipient.engineer == "Sam Carter"
    directory.update_recipient(session, recipient, "SEWA", "PO Box 2")
    assert recipient.engineer == "Sam Carter"
    directory.update_recipient(session, recipient, "SEWA", "PO Box 2", "   ")
    assert recipient.engineer == ""


def test_r3_the_engineer_prints_in_subject_text_html_and_word(
    session, world, monkeypatch
):
    both = "[{{ recipient.engineer }}]|[{{ authority.engineer }}]"
    mts.update_template_texts(session, world.mt.templates[0], both, both)
    doc = sending.send(session, world.draft)
    assert (doc.subject, doc.body) == ("[Sam Carter]|[Sam Carter]",) * 2
    html = archive.absolute(doc.docx_file).read_text("utf-8")
    assert "<div>[Sam Carter]</div>" in html
    assert "SEWA<br>PO Box 1<br>Sharjah" in html  # {{ recipient }} is unchanged
    mts.store_letter_template("en", _word_letter("{{ recipient.engineer }}"), "docx")
    _fake_word(monkeypatch)
    word = sending.send(session, world.draft, allow_duplicate=True)
    assert _word_text(archive.absolute(word.docx_file)) == "Sam Carter"


def test_r3_the_recipient_block_still_prints_only_name_and_address(session, world):
    mts.update_template_texts(session, world.mt.templates[0], "S", "{{ recipient }}")
    assert sending.render(session, world.draft, "R").body == "SEWA\nPO Box 1\nSharjah"


def test_r3_arabic_and_ampersands_are_printed_as_typed(session, world):
    directory.update_recipient(
        session, world.recipient, "SEWA", "PO Box 1", "م. أحمد & Co <1>"
    )
    mts.update_template_texts(
        session, world.mt.templates[0], "S", "{{ recipient.engineer }}"
    )
    assert sending.render(session, world.draft, "R").body == "م. أحمد & Co <1>"
    doc = sending.send(session, world.draft)
    html = archive.absolute(doc.docx_file).read_text("utf-8")
    assert "[م. أحمد &amp; Co &lt;1&gt;]" in html


def test_r3_no_engineer_or_no_recipient_prints_empty_text_and_if_is_skipped(
    session, world, monkeypatch
):
    body = "[{{ recipient.engineer }}]{% if recipient.engineer %}yes{% endif %}"
    mts.update_template_texts(session, world.mt.templates[0], "S", body)
    directory.update_recipient(session, world.recipient, "SEWA", "PO Box 1", "")
    assert sending.render(session, world.draft, "R").body == "[]"
    world.draft.recipient = None
    assert sending.render(session, world.draft, "R").body == "[]"
    mts.store_letter_template("en", _word_letter("[{{ recipient.engineer }}]"), "docx")
    _fake_word(monkeypatch)
    doc = sending.send(session, world.draft)
    assert _word_text(archive.absolute(doc.docx_file)) == "[]"
    html_context = documents.build_context(
        world.project, None, TODAY, "R", "S", "B", {}
    )
    assert html_context["recipient"].engineer == ""


def test_r3_the_reference_lists_the_variable_and_the_sample_prints_it(
    session, world, tmp_path
):
    row = next(
        r
        for r in variables.reference_rows([])
        if r["Variable"] == "{{ recipient.engineer }}"
    )
    assert row["Example"] == "Omar Nasser"
    assert "recipient.engineer" in {v.name for v in variables.VARIABLES}
    mts.update_template_texts(
        session, world.mt.templates[0], "S", "Dear {{ recipient.engineer }}"
    )
    result = mts.render_sample(session, world.mt, world.mt.templates[0], tmp_path / "s")
    assert result.body == "Dear Omar Nasser"


def test_r3_an_email_note_with_the_variable_can_be_saved(session, world):
    cover.save_cover_note("en", "Dear {{ recipient.engineer }}")
    assert cover.get_cover_note("en") == "Dear {{ recipient.engineer }}"


def _workbook(sheets: dict) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_r3_excel_round_trips_the_engineer(session, tmp_path):
    directory.create_recipient(session, "SEWA", "PO Box 1", "Sam Carter")
    data = transfer.export_workbook(session)
    other = make_engine(tmp_path / "other.db")
    init_db(other)
    with session_scope(other) as s:
        assert transfer.import_workbook(s, data).ok
        assert [r.engineer for r in directory.list_recipients(s)] == ["Sam Carter"]
    other.dispose()


def test_r3_a_workbook_without_the_column_or_with_an_empty_cell_keeps_the_engineer(
    session,
):
    recipient = directory.create_recipient(session, "SEWA", "PO Box 1", "Sam Carter")
    report = transfer.import_workbook(
        session, _workbook({"Recipients": [["Name", "Address"], ["SEWA", "PO Box 2"]]})
    )
    assert report.ok and report.updated["Recipients"] == 1
    assert (recipient.address, recipient.engineer) == ("PO Box 2", "Sam Carter")
    empty = _workbook({"Recipients": [["Name", "Engineer"], ["SEWA", ""]]})
    assert transfer.import_workbook(session, empty).ok
    assert recipient.engineer == "Sam Carter"
    filled = _workbook({"Authorities": [["Name", "Engineer"], ["SEWA", "Lee Hart"]]})
    assert transfer.import_workbook(session, filled).ok
    assert recipient.engineer == "Lee Hart"


def test_r3_a_too_long_engineer_in_excel_imports_nothing(session):
    data = _workbook(
        {
            "Recipients": [
                ["Name", "Engineer"],
                ["Good", "Sam"],
                ["Bad", "x" * 201],
            ]
        }
    )
    report = transfer.import_workbook(session, data)
    assert not report.ok
    assert report.errors == [
        "Recipients row 3: Engineer name must be at most 200 characters."
    ]
    assert directory.list_recipients(session, include_archived=True) == []


# ---- R3: the upgrade ----------------------------------------------------------------


def _sql(conn, sql: str) -> None:
    conn.execute(text(sql))


def _database_at_0014(engine) -> None:
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0014")
        _sql(
            conn,
            "INSERT INTO message_type (id, name, tracked_as_invoice, default_cc, "
            "ref_format, ref_scope, archived, created_at) "
            "VALUES (1, 'NOC', 0, '', '', 'continuous', 0, '2026-01-01')",
        )
        _sql(
            conn,
            "INSERT INTO project (id, name, code, notes, status, custom_values, "
            "archived, created_at, client_name) VALUES (1, 'Tower', 'R1', '', "
            "'active', '{}', 0, '2026-01-01', 'Acme')",
        )
        _sql(
            conn,
            "INSERT INTO recipient (id, name, address, archived, created_at) VALUES "
            "(1, 'هيئة الكهرباء', 'دبي', 0, '2026-01-01'), "
            "(2, 'SEWA', 'PO Box 1', 1, '2026-01-01')",
        )
        _sql(conn, "INSERT INTO project_recipient VALUES (1, 1)")
        _sql(
            conn,
            "INSERT INTO document (id, ref, message_type_id, client_name, "
            "project_id, recipient_id, language, doc_date, params, subject, body, "
            "to_addresses, cc_addresses, bcc_address, official, status, error, "
            "docx_file, pdf_file, created_at) VALUES (1, 'SRM/R1/001', 1, 'Acme', 1, "
            "1, 'en', '2026-01-02', '{}', 'Old', 'Body', '[]', '[]', '', 1, 'sent', "
            "'', '', '', '2026-01-02 10:00:00')",
        )


def _rows(engine, sql: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql))]


@pytest.fixture
def old_engine(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    _database_at_0014(engine)
    yield engine
    engine.dispose()


_KEPT = (
    "SELECT id, name, address, archived, created_at FROM recipient ORDER BY id",
    "SELECT * FROM project_recipient",
    "SELECT * FROM document",
    "SELECT * FROM project",
)


def test_r3_the_upgrade_keeps_every_row_and_starts_with_no_engineer(
    old_engine, tmp_path
):
    before = [_rows(old_engine, sql) for sql in _KEPT]
    init_db(old_engine)
    assert [_rows(old_engine, sql) for sql in _KEPT] == before
    assert _rows(old_engine, "SELECT engineer FROM recipient ORDER BY id") == [
        ("",),
        ("",),
    ]
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0015",)]
    assert (tmp_path / "old.db.before-0015.bak").exists()
    assert _rows(old_engine, "PRAGMA foreign_key_check") == []


def test_r3_a_failed_upgrade_leaves_0014_and_a_retry_works(old_engine):
    with old_engine.begin() as conn:  # makes adding the column fail
        _sql(conn, "ALTER TABLE recipient ADD COLUMN engineer VARCHAR(200)")
    with pytest.raises(Exception, match="engineer"):
        init_db(old_engine)
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0014",)]
    assert _rows(old_engine, "SELECT count(*) FROM recipient") == [(2,)]
    with old_engine.begin() as conn:
        _sql(conn, "ALTER TABLE recipient DROP COLUMN engineer")
    init_db(old_engine)
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0015",)]
    assert _rows(old_engine, "SELECT count(*) FROM recipient") == [(2,)]


def test_r3_going_back_is_not_supported(old_engine):
    init_db(old_engine)
    with old_engine.begin() as conn, pytest.raises(NotImplementedError):
        command.downgrade(alembic_config(conn), "0014")


def test_r3_a_new_database_has_the_column(engine):
    columns = {c["name"] for c in inspect(engine).get_columns("recipient")}
    assert "engineer" in columns
    with session_scope(engine) as s:
        assert s.scalars(select(Recipient)).all() == []


# ---- R4: project roles --------------------------------------------------------------

ROLE_LABELS = [
    "Project manager name",
    "Project manager email",
    "Designer name",
    "Designer email",
    "Project surveyor name",
    "Project surveyor email",
]


def test_r4_new_project_dialog_and_edit_form_use_the_role_labels(session):
    directory.create_project(session, "Tower", "R18")
    session.commit()
    at = _page("directory.py", "Projects")
    at.button(key="add_project").click().run()
    labels = [t.label for t in at.text_input]
    assert all(label in labels for label in ROLE_LABELS)
    assert not [label for label in labels if label.startswith("Engineer")]
    at = _page("directory.py", "Projects", edit_pick_project_0_False=1)
    labels = [t.label for t in at.text_input]
    assert all(label in labels for label in ROLE_LABELS)
    page_text = " ".join(
        [*labels, *(c.value for c in at.caption), *(m.value for m in at.markdown)]
    )
    assert "Engineer 1" not in page_text and "Engineer 3" not in page_text


def test_r4_a_bad_designer_email_names_designer_email(session):
    with pytest.raises(ValueError, match="Designer email: 'x@' is not a valid"):
        directory.create_project(session, "Tower", details={"engineer2_email": "x@"})


def test_r4_export_headers_use_the_roles_and_an_old_workbook_fills_the_same_people(
    session,
):
    directory.create_project(
        session,
        "Tower",
        details={"engineer1_name": "Sam", "engineer3_email": "ana@acme.com"},
    )
    book = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    header = [c.value for c in book["Projects"][1]]
    assert header[4:11] == ["Client", *ROLE_LABELS]
    old = _workbook(
        {
            "Projects": [
                ["Name", "Engineer 1 name", "Engineer 2 name", "Engineer 3 email"],
                ["Bridge", "Sam", "Lee", "ana@acme.com"],
            ]
        }
    )
    assert transfer.import_workbook(session, old).ok
    bridge = next(p for p in directory.list_projects(session) if p.name == "Bridge")
    assert (bridge.engineer1_name, bridge.engineer2_name) == ("Sam", "Lee")
    assert bridge.engineer3_email == "ana@acme.com"


def test_r4_a_new_header_wins_over_an_old_one_and_an_empty_one_falls_back(session):
    data = _workbook(
        {
            "Projects": [
                ["Name", "Designer name", "Engineer 2 name", "Engineer 3 name"],
                ["Bridge", "New", "Old", "Kept"],
                ["Dam", "", "Old", ""],
            ]
        }
    )
    assert transfer.import_workbook(session, data).ok
    bridge, dam = directory.list_projects(session)[:2]
    assert (bridge.engineer2_name, bridge.engineer3_name) == ("New", "Kept")
    assert dam.engineer2_name == "Old"


def test_r4_a_custom_field_labelled_engineer_1_name_does_not_fill_the_manager(
    session,
):
    session.add(
        CustomFieldDef(
            scope="project", key="eng", label="Engineer 1 name", field_type="text"
        )
    )
    session.flush()
    directory.create_project(
        session,
        "Tower",
        custom_values={"eng": "Typed"},
        details={"engineer1_name": "Sam"},
    )
    header = [
        c.value
        for c in load_workbook(io.BytesIO(transfer.export_workbook(session)))[
            "Projects"
        ][1]
    ]
    assert header[-1] == "Engineer 1 name (field)"
    again = _workbook(
        {"Projects": [["Name", "Engineer 1 name (field)"], ["Tower", "Changed"]]}
    )
    assert transfer.import_workbook(session, again).ok
    (project,) = directory.list_projects(session)
    assert project.engineer1_name == "Sam"
    assert project.custom_values == {"eng": "Changed"}


def test_r4_project_variables_print_as_before_and_are_described_by_role(session, world):
    rows = {r["Variable"]: r for r in variables.reference_rows([])}
    description = rows["{{ project.engineer2_name }}"]["What it prints"]
    assert description == "Designer's name (may be empty)"
    directory.update_project(
        session,
        world.project,
        "Tower",
        "R18",
        "",
        "active",
        {},
        {"engineer1_name": "Sam", "engineer2_email": "lee@acme.com"},
    )
    mts.update_template_texts(
        session,
        world.mt.templates[0],
        "S",
        "{{ project.engineer1_name }}|{{ project.engineer2_email }}",
    )
    assert sending.render(session, world.draft, "R").body == "Sam|lee@acme.com"
