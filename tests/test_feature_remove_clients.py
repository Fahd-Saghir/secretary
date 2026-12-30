"""Acceptance tests for "remove the client system" (docs/features/remove-clients).

No test here needs Microsoft Word: letters are HTML with a fake PDF engine, or
Word letters with a fake converter.
"""

import datetime as dt
import io
import json
from pathlib import Path

import pytest
import streamlit as st
from alembic import command
from openpyxl import Workbook, load_workbook
from sqlalchemy import inspect, select, text
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import Document, Invoice
from secretary.db.session import alembic_config
from secretary.services import (
    archive,
    cover,
    custom_fields,
    directory,
    documents,
    refs,
    sending,
    transfer,
    variables,
)
from secretary.services import message_types as mts
from secretary.services.letter_style import load_style

PAGES = Path(secretary.ui.__file__).parent / "pages"
TODAY = dt.date(2026, 12, 4)
HTML_LETTER = b"<html><body><p>{{ ref }}</p><div>{{ body }}</div></body></html>"


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))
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


@pytest.fixture
def world(session, monkeypatch):
    """A project with a Client text, a contact, an HTML letter and a message type."""
    _fake_pdf(monkeypatch)
    mts.store_letter_template("en", HTML_LETTER, "html")
    project = directory.create_project(
        session, "Tower", "R18", details={"client_name": "Acme Ltd"}
    )
    authority = directory.create_authority(session, "SEWA", "PO Box 1")
    contact = directory.create_contact(session, authority, "Chief", "Sam", "")
    mt = mts.create_message_type(session, "NOC", "en")
    mts.update_template_texts(
        session, mt.templates[0], "NOC {{ project.name }}", "For {{ project.client }}"
    )
    session.commit()
    draft = sending.Draft(
        project=project,
        message_type=mt,
        language="en",
        authority=authority,
        contacts=[contact],
        date=TODAY,
        send_email=False,
    )
    return type("W", (), {"project": project, "mt": mt, "draft": draft})


def _count_documents(session) -> int:
    return len(session.scalars(select(Document)).all())


# ---- R1: no Clients page parts ----------------------------------------------------


def _directory_page(tab="Projects"):
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = tab
    return at


def _seed_directory(session):
    project = directory.create_project(
        session, "Tower", "R18", details={"client_name": "Acme Ltd"}
    )
    directory.create_project(session, "Mall", "M1")
    authority = directory.create_authority(session, "SEWA")
    directory.set_links(authority, projects=[project])
    session.commit()


def test_r1_the_page_has_only_projects_authorities_and_excel_tabs(session):
    at = _directory_page().run()
    assert not at.exception
    assert [t.label for t in at.tabs] == [
        "Projects",
        "Authorities",
        "Import / export (Excel)",
    ]


def test_r1_no_client_picker_in_new_dialogs_edit_forms_or_tables(session):
    _seed_directory(session)
    for tab, new_button, pick in (
        ("Projects", "add_project", "edit_pick_project_0_False"),
        ("Authorities", "add_authority", "edit_pick_authority_0_False"),
    ):
        at = _directory_page(tab).run()
        assert "Clients" not in at.dataframe[0].value.columns
        at.button(key=new_button).click().run()
        assert not at.exception
        assert "Clients" not in [m.label for m in at.multiselect]
        assert not [b for b in at.button if "client" in b.label.lower()]
        at = _directory_page(tab)
        at.session_state[pick] = 1
        at.run()
        assert not at.exception
        assert "Clients" not in [m.label for m in at.multiselect]
        assert [m.label for m in at.multiselect]  # the other link picker is there


def test_r1_several_projects_offer_delete_but_no_move_panel(session):
    _seed_directory(session)
    at = _directory_page()
    at.session_state["projects_table_0_False"] = {
        "selection": {"rows": [0, 1], "columns": [], "cells": []}
    }
    at.run()
    assert not at.exception
    assert any(b.label == "Delete 2 selected projects" for b in at.button)
    assert not at.radio
    assert not [e for e in at.expander if "client" in e.label.lower()]
    assert "Clients" not in [m.label for m in at.multiselect]


def test_r1_the_directory_has_no_client_functions():
    for name in (
        "create_client",
        "update_client",
        "list_clients",
        "delete_client",
        "link_projects_to_clients",
    ):
        assert not hasattr(directory, name)
    with pytest.raises(TypeError):
        directory.set_links(None, clients=[])


# ---- R2: no client on Create a letter -------------------------------------------


def test_r2_the_send_page_has_no_client_selector(world):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    assert not [b for b in at.selectbox if "client" in b.label.lower()]


def test_r2_a_pdf_only_letter_is_numbered_by_project_and_prints_the_projects_client(
    session, world
):
    doc = sending.send(session, world.draft)
    assert doc.ref == "SRM/R18/001"
    assert doc.status == "generated"
    assert doc.body == "For Acme Ltd"  # {{ project.client }}


def test_r2_the_numbering_does_not_depend_on_the_client_text(session, world):
    first = sending.send(session, world.draft)
    world.project.client_name = "Someone else"
    second = sending.send(session, world.draft, allow_duplicate=True)
    assert (first.ref, second.ref) == ("SRM/R18/001", "SRM/R18/002")
    assert refs.suggest_ref(session, world.project) == "SRM/R18/003"


def test_r2_a_project_must_be_active_to_send(session, world):
    directory.set_archived(session, world.project, True)
    with pytest.raises(ValueError, match="project and message type must both"):
        sending.send(session, world.draft)
    assert _count_documents(session) == 0


# ---- R3: Timeline, Invoices and Send log ----------------------------------------


@pytest.fixture
def logs(session, world):
    """An old letter (own client name), a new one, and one with no client."""
    mt_invoice = mts.create_message_type(session, "Invoice", "en", "", True)
    other = directory.create_project(session, "Mall", "M1")
    session.flush()

    def add(ref, project, client, mt, date, **extra):
        doc = Document(
            ref=ref,
            message_type_id=mt.id,
            client_name=client,
            project_id=project.id,
            language="en",
            doc_date=date,
            status="sent",
            created_at=dt.datetime.combine(date, dt.time(9)),
            subject=ref,
            **extra,
        )
        session.add(doc)
        session.flush()
        return doc

    old = add("OLD/1", world.project, "Old Client Co", world.mt, dt.date(2026, 1, 5))
    new = add("NEW/1", world.project, "Acme Ltd", world.mt, dt.date(2026, 6, 5))
    bare = add("BARE/1", other, "", world.mt, dt.date(2026, 7, 5))
    for ref, project, client, amount, due in (
        ("INV/1", world.project, "Old Client Co", "100", "2026-12-31"),
        ("INV/2", world.project, "Acme Ltd", "50", "2026-01-01"),
        ("INV/3", other, "", "7", "2026-12-31"),
    ):
        doc = add(
            ref,
            project,
            client,
            mt_invoice,
            dt.date(2026, 2, 1),
            params={"amount": amount, "due_date": due},
        )
        session.add(
            Invoice(document=doc, amount=amount, due_date=dt.date.fromisoformat(due))
        )
    world.project.client_name = "Changed Later"  # must not change the logs
    session.commit()
    return type("L", (), {"old": old, "new": new, "bare": bare, "other": other})


def _page(name):
    return AppTest.from_file(str(PAGES / f"{name}.py"), default_timeout=30).run()


def _client_by_ref(at) -> dict:
    table = at.dataframe[0].value
    return dict(zip(table["Ref"], table["Client"], strict=True))


@pytest.mark.parametrize("page", ["send_log", "timeline", "invoices"])
def test_r3_every_page_shows_the_letters_own_client_not_the_projects_current_one(
    logs, page
):
    at = _page(page)
    assert not at.exception
    shown = _client_by_ref(at)
    expected = {"OLD/1": "Old Client Co", "NEW/1": "Acme Ltd", "BARE/1": ""}
    if page == "invoices":
        expected = {"INV/1": "Old Client Co", "INV/2": "Acme Ltd", "INV/3": ""}
    for ref, client in expected.items():
        assert shown[ref] == client
    assert "Changed Later" not in set(shown.values())


@pytest.mark.parametrize("page", ["timeline", "invoices"])
def test_r3_no_client_selector_on_timeline_and_invoices(logs, page):
    at = _page(page)
    assert "Client" not in [b.label for b in at.selectbox]
    assert "Project" in [b.label for b in at.selectbox]


def test_r3_timeline_filters_by_project_type_status_and_dates(logs, world):
    at = _page("timeline")
    assert {"Project", "Message type", "Status"} <= {b.label for b in at.selectbox}
    assert len(at.date_input) == 1
    next(b for b in at.selectbox if b.label == "Project").select(logs.other.id).run()
    assert not at.exception
    assert set(at.dataframe[0].value["Ref"]) == {"BARE/1", "INV/3"}
    next(b for b in at.selectbox if b.label == "Message type").select(world.mt.id).run()
    assert list(at.dataframe[0].value["Ref"]) == ["BARE/1"]


def test_r3_invoice_totals_per_project_are_unchanged(logs, world):
    at = _page("invoices")
    assert [m.value for m in at.metric] == ["157.00", "50.00"]
    next(b for b in at.selectbox if b.label == "Project").select(world.project.id).run()
    assert [m.value for m in at.metric] == ["150.00", "50.00"]
    next(b for b in at.selectbox if b.label == "Project").select(logs.other.id).run()
    assert [m.value for m in at.metric] == ["7.00", "0.00"]
    next(b for b in at.selectbox if b.label == "Status").select("overdue").run()
    assert not at.exception


# ---- R4: template fields ---------------------------------------------------------


def test_r4_the_variable_reference_has_no_client_entries_but_project_client():
    names = {v.name for v in variables.VARIABLES}
    assert not [n for n in names if n.startswith("client.")]
    assert "project.client" in names
    assert "client" in variables.PROJECT_KEYS


def test_r4_no_client_in_reference_rows_or_the_excel_file(session):
    rows = variables.reference_rows([])
    assert not [r for r in rows if r["Variable"].startswith("{{ client.")]
    assert any(r["Variable"] == "{{ project.client }}" for r in rows)
    book = load_workbook(io.BytesIO(variables.to_xlsx(rows)))
    cells = [c.value for sheet in book for row in sheet.iter_rows() for c in row]
    assert not [c for c in cells if isinstance(c, str) and "client." in c]


def _counter(session) -> int:
    return (
        session.scalar(
            text("SELECT coalesce(max(last_value), 0) FROM project_ref_sequence")
        )
        or 0
    )


def _nothing_used(session):
    assert _count_documents(session) == 0
    assert _counter(session) == 0


def test_r4_an_html_letter_with_client_name_stops_with_a_clear_message(session, world):
    mts.store_letter_template(
        "en", b"<p>{{ client.name }}</p><div>{{ body }}</div>", "html"
    )
    with pytest.raises(ValueError, match="client"):
        sending.send(session, world.draft)
    _nothing_used(session)


def test_r4_a_word_letter_with_client_name_stops_with_a_clear_message(
    session, world, monkeypatch
):
    from docx import Document as WordDocument

    _fake_word(monkeypatch)
    letter = WordDocument()
    letter.add_paragraph("{{ client.name }} {{ body }}")
    buffer = io.BytesIO()
    letter.save(buffer)
    mts.store_letter_template("en", buffer.getvalue(), "docx")
    with pytest.raises(ValueError, match="client"):
        sending.send(session, world.draft)
    _nothing_used(session)


def test_r4_a_message_text_with_client_name_stops_before_a_number_is_used(
    session, world
):
    world.mt.templates[0].body_template = "Dear {{ client.name }}"
    with pytest.raises(ValueError, match="client"):
        sending.send(session, world.draft)
    world.mt.templates[0].body_template = "Fine"
    world.mt.templates[0].subject_template = "{{ client.name }}"
    with pytest.raises(ValueError, match="client"):
        sending.send(session, world.draft)
    _nothing_used(session)


def test_r4_a_saved_email_note_with_client_name_stops_the_email_send(
    session, world, monkeypatch
):
    world.draft.send_email = True
    world.draft.contacts = [
        directory.create_contact(session, world.draft.authority, "Mail", "", "m@x.com")
    ]
    cover._path().write_text(
        json.dumps({"en": "Dear {{ client.name }}"}), encoding="utf-8"
    )
    monkeypatch.setattr(
        "secretary.services.sending.load_smtp",
        lambda s: type("S", (), {"validate": lambda self: None, "login": "x"})(),
    )
    monkeypatch.setattr("secretary.services.smtp.get_password", lambda login: "pw")
    with pytest.raises(ValueError, match="client"):
        sending.send(session, world.draft)
    _nothing_used(session)
    # a PDF-only letter does not use the note
    world.draft.send_email = False
    assert sending.send(session, world.draft).status == "generated"


def test_r4_new_notes_cannot_use_client_fields(session):
    with pytest.raises(ValueError, match="client"):
        cover.save_cover_note("en", "Dear {{ client.name }}")
    cover.save_cover_note("en", "For {{ project.client }}")


def test_r4_the_samples_and_the_style_preview_work_without_client_fields(
    session, world, tmp_path
):
    result = mts.render_sample(session, world.mt, world.mt.templates[0], tmp_path / "s")
    assert result.body == "For Sample Client Co."
    files, _note = mts.render_style_preview(
        session, "en", load_style(session, "en"), tmp_path / "p"
    )
    assert files.pdf_path.exists()
    assert cover.render_cover_note("en", cover._sample_context("en"))


def test_r4_the_settings_note_help_names_project_client():
    at = _page("settings")
    assert not at.exception
    captions = " ".join(c.value for c in at.caption)
    assert "{{ project.client }}" in captions and "client.name" not in captions


# ---- R5: archive folder ---------------------------------------------------------


def test_r5_relative_paths_have_no_client_level():
    docx, pdf = archive.relative_paths("Tower", TODAY.replace(year=2026), "SRM/R18/001")
    assert (docx, pdf) == ("Tower/2026/SRM_R18_001.docx", "Tower/2026/SRM_R18_001.pdf")
    assert archive.relative_paths("برج", TODAY, "R1", "html")[0] == "برج/2026/R1.html"


def test_r5_a_new_letter_is_filed_under_project_and_year(session, world):
    doc = sending.send(session, world.draft)
    assert doc.docx_file == "Tower/2026/SRM_R18_001.html"
    assert archive.absolute(doc.docx_file).exists()
    assert archive.absolute(doc.pdf_file).exists()
    assert archive.absolute("Tower/2026/SRM_R18_001.pdf") == archive.absolute(
        doc.pdf_file
    )


def test_r5_a_letter_filed_under_a_client_still_opens_from_the_send_log(session, world):
    old = "Acme/Tower/2026/SRM_R18_009"
    archive.absolute(f"{old}.pdf").parent.mkdir(parents=True)
    archive.absolute(f"{old}.pdf").write_bytes(b"%PDF-old")
    session.add(
        Document(
            ref="SRM/R18/009",
            message_type_id=world.mt.id,
            project_id=world.project.id,
            language="en",
            doc_date=TODAY,
            status="sent",
            docx_file=f"{old}.docx",
            pdf_file=f"{old}.pdf",
            client_name="Acme",
        )
    )
    session.commit()
    at = _page("send_log")
    assert not at.exception
    assert [b.label for b in at.get("download_button")] == ["Download PDF"]


# ---- R6: Excel -------------------------------------------------------------------


def _book(**sheets) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name.replace("_", " "))
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_r6_export_has_no_clients_sheet_or_link_columns(session):
    _seed_directory(session)
    book = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    assert "Clients" not in book.sheetnames
    for sheet in ("Projects", "Authorities"):
        assert "Clients" not in [c.value for c in book[sheet][1]]
    assert "Client" in [c.value for c in book["Projects"][1]]


OLD_WORKBOOK_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
OLD_WORKBOOK = {
    "Clients": [["Name", "Abbreviation"], ["Acme", "AC"]],
    "Projects": [
        ["Name", "Code", "Clients", "Client"],
        ["Tower", "R18", "Acme; Nobody Known", "Acme Ltd"],
        ["Mall", "M1", "", ""],
    ],
    "Authorities": [["Name", "Clients", "Projects"], ["SEWA", "Acme", "Tower"]],
}


def test_r6_an_old_workbook_imports_its_other_rows_with_exactly_one_note(session):
    report = transfer.import_workbook(session, _book(**OLD_WORKBOOK))
    assert report.ok, report.errors
    assert report.notes == [transfer.OLD_CLIENTS_NOTE]
    assert "ignored" in transfer.OLD_CLIENTS_NOTE
    tower, mall = directory.list_projects(session)[::-1]
    assert (tower.name, tower.client_name) == ("Tower", "Acme Ltd")
    assert mall.client_name == ""
    (authority,) = directory.list_authorities(session)
    assert [p.name for p in authority.projects] == ["Tower"]


def test_r6_a_clients_column_alone_gives_the_note(session):
    book = _book(Projects=[["Name", "Clients"], ["Tower", "Acme"]])
    assert transfer.import_workbook(session, book).notes == [transfer.OLD_CLIENTS_NOTE]
    book = _book(Authorities=[["Name", "Clients"], ["SEWA", "Acme"]])
    assert transfer.import_workbook(session, book).notes == [transfer.OLD_CLIENTS_NOTE]


def test_r6_a_clients_only_workbook_is_ok_with_the_note(session):
    report = transfer.import_workbook(session, _book(Clients=[["Name"], ["Acme"]]))
    assert report.ok and report.summary() == "nothing to import"
    assert report.notes == [transfer.OLD_CLIENTS_NOTE]
    assert directory.list_projects(session) == []


def test_r6_a_new_workbook_has_no_note(session):
    _seed_directory(session)
    report = transfer.import_workbook(session, transfer.export_workbook(session))
    assert report.ok and report.notes == []


def test_r6_a_workbook_with_no_known_sheet_is_still_refused(session):
    report = transfer.import_workbook(session, _book(Other=[["x"]]))
    assert not report.ok and "Clients" not in report.errors[0]


def test_r6_a_project_field_labelled_clients_is_not_filled_from_an_old_link(session):
    custom_fields.create_definition(session, "project", "Clients", "text")
    directory.create_project(session, "Tower", custom_values={"clients": "mine"})
    session.flush()
    book = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    header = [c.value for c in book["Projects"][1]]
    assert "Clients (field)" in header and "Clients" not in header
    report = transfer.import_workbook(
        session, _book(Projects=[["Name", "Clients"], ["Tower", "Acme"]])
    )
    assert report.ok and report.notes == [transfer.OLD_CLIENTS_NOTE]
    (project,) = directory.list_projects(session)
    assert project.custom_values["clients"] == "mine"


def test_r6_the_page_shows_the_note_after_an_import(session):
    session.commit()
    at = _directory_page("Import / export (Excel)").run()
    at.get("file_uploader")[0].upload(
        "old.xlsx", _book(**OLD_WORKBOOK), OLD_WORKBOOK_TYPE
    )
    at.run()
    next(b for b in at.button if b.label == "Import").click().run()
    assert not at.exception and not at.error
    message = " ".join(s.value for s in at.success)
    assert "Imported" in message and transfer.OLD_CLIENTS_NOTE in message


# ---- R7: the upgrade -------------------------------------------------------------


def _sql(conn, sql: str, **params) -> None:
    conn.execute(text(sql), params)


def _database_at_0011(engine) -> None:
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0011")
        _sql(
            conn,
            "INSERT INTO message_type (id, name, tracked_as_invoice, default_cc, "
            "ref_format, ref_scope, archived, created_at) "
            "VALUES (1, 'NOC', 1, '', '', 'continuous', 0, '2026-01-01')",
        )
        for cid, name, archived in (
            (1, "zeta", 0),
            (2, "Acme Ltd", 0),
            (3, "شركة", 1),
        ):
            _sql(
                conn,
                "INSERT INTO client (id, name, abbreviation, notes, address, "
                "archived, created_at) VALUES (:i, :n, 'X', 'notes', 'addr', :a, "
                "'2026-01-01')",
                i=cid,
                n=name,
                a=archived,
            )
        for pid, name, code, client in (
            (1, "Empty two links", "R1", ""),
            (2, "Filled", "R2", "Typed by owner"),
            (3, "No links", "R3", ""),
            (4, "Arabic only", "R4", ""),
        ):
            _sql(
                conn,
                "INSERT INTO project (id, name, code, notes, status, custom_values, "
                "archived, created_at, client_name) VALUES (:i, :n, :c, '', "
                "'active', '{}', 0, '2026-01-01', :cl)",
                i=pid,
                n=name,
                c=code,
                cl=client,
            )
        for client_id, project_id in ((1, 1), (2, 1), (1, 2), (3, 4)):
            _sql(
                conn,
                "INSERT INTO client_project VALUES (:c, :p)",
                c=client_id,
                p=project_id,
            )
        _sql(
            conn,
            "INSERT INTO authority (id, name, address, archived, created_at) "
            "VALUES (1, 'SEWA', '', 0, '2026-01-01')",
        )
        _sql(conn, "INSERT INTO client_authority VALUES (1, 1)")
        _sql(
            conn,
            "INSERT INTO contact (id, authority_id, name, title, email, archived, "
            "created_at) VALUES (1, 1, 'Sam', 'Chief', 's@x.com', 0, '2026-01-01')",
        )
        for did, ref, project, client, files in (
            (1, "SRM/R1/001", 1, 1, "zeta/Empty two links/2026/SRM_R1_001"),
            (2, "SRM/R1/002", 1, None, "No client/Empty two links/2026/SRM_R1_002"),
            (3, "SRM/R2/001", 2, 2, "Acme Ltd/Filled/2026/SRM_R2_001"),
            (4, "SRM/R4/001", 4, 3, "شركة/Arabic only/2026/SRM_R4_001"),
        ):
            _sql(
                conn,
                "INSERT INTO document (id, ref, message_type_id, client_id, "
                "project_id, authority_id, language, doc_date, params, subject, body, "
                "to_addresses, cc_addresses, bcc_address, official, status, error, "
                "docx_file, pdf_file, created_at) VALUES (:i, :r, 1, :c, :p, 1, "
                "'en', '2026-01-02', '{\"amount\": \"5\"}', 'Subject', 'Body', "
                "'[\"s@x.com\"]', '[]', '', 1, 'sent', '', :d, :f, '2026-01-02 10:00:00')",
                i=did,
                r=ref,
                c=client,
                p=project,
                d=files + ".docx",
                f=files + ".pdf",
            )
        _sql(
            conn,
            "INSERT INTO invoice (id, document_id, amount, due_date, created_at) "
            "VALUES (7, 1, '5', '2026-02-01', '2026-01-02')",
        )
        _sql(conn, "INSERT INTO document_contact VALUES (1, 1)")
        _sql(conn, "INSERT INTO project_ref_sequence VALUES (1, 5)")
        _sql(conn, "INSERT INTO project_ref_sequence VALUES (2, 1)")


def _rows(engine, sql: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql))]


@pytest.fixture
def old_engine(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    _database_at_0011(engine)
    yield engine
    engine.dispose()


def test_r7_projects_with_an_empty_client_get_the_first_linked_client(old_engine):
    init_db(old_engine)
    assert _rows(old_engine, "SELECT client_name FROM project ORDER BY id") == [
        ("Acme Ltd",),  # "Acme Ltd" sorts before "zeta"
        ("Typed by owner",),  # already filled: left alone
        ("",),  # no link
        ("شركة",),  # an archived client counts; Arabic is copied unchanged
    ]


def test_r7_letters_keep_their_clients_name_and_everything_else(old_engine):
    before = _rows(
        old_engine,
        "SELECT id, ref, message_type_id, project_id, authority_id, language, "
        "doc_date, params, subject, body, to_addresses, status, docx_file, "
        "pdf_file, created_at, official FROM document ORDER BY id",
    )
    init_db(old_engine)
    after = _rows(
        old_engine,
        "SELECT id, ref, message_type_id, project_id, authority_id, language, "
        "doc_date, params, subject, body, to_addresses, status, docx_file, "
        "pdf_file, created_at, official FROM document ORDER BY id",
    )
    assert after == before
    assert _rows(old_engine, "SELECT id, client_name FROM document ORDER BY id") == [
        (1, "zeta"),
        (2, "Acme Ltd"),
        (3, "Acme Ltd"),
        (4, "شركة"),
    ]


def test_r7_invoice_contact_link_and_counters_are_kept(old_engine):
    init_db(old_engine)
    assert _rows(old_engine, "SELECT id, document_id, amount FROM invoice") == [
        (7, 1, "5")
    ]
    assert _rows(old_engine, "SELECT * FROM document_contact") == [(1, 1)]
    assert _rows(old_engine, "SELECT * FROM project_ref_sequence ORDER BY 1") == [
        (1, 5),
        (2, 1),
    ]
    with session_scope(old_engine) as s:
        project = next(p for p in directory.list_projects(s) if p.code == "R1")
        assert refs.suggest_ref(s, project) == "SRM/R1/006"
        letter = s.scalars(select(Document).where(Document.id == 1)).one()
        assert letter.client_name == "zeta" and letter.authority.name == "SEWA"
        assert [c.name for c in letter.contacts] == ["Sam"]


def test_r7_the_client_tables_and_column_are_gone_and_foreign_keys_hold(old_engine):
    init_db(old_engine)
    tables = set(inspect(old_engine).get_table_names())
    assert not tables & {"client", "client_project", "client_authority"}
    columns = {c["name"] for c in inspect(old_engine).get_columns("document")}
    assert "client_id" not in columns and "client_name" in columns
    assert _rows(old_engine, "PRAGMA foreign_key_check") == []
    indexes = {i["name"] for i in inspect(old_engine).get_indexes("document")}
    assert indexes == {
        "ix_document_project",
        "ix_document_created",
        "ix_document_authority",
    }


def test_r7_start_up_makes_a_backup_first(old_engine, tmp_path):
    init_db(old_engine)
    backup = tmp_path / "old.db.before-0012.bak"
    assert backup.exists()
    copy = make_engine(backup)
    assert _rows(copy, "SELECT count(*) FROM client") == [(3,)]
    copy.dispose()


def test_r7_a_failure_inside_the_upgrade_leaves_the_old_database_intact(old_engine):
    with old_engine.begin() as conn:  # makes the last step (drop client) fail
        _sql(conn, "CREATE TABLE blocker (client_id INTEGER REFERENCES client (id))")
        _sql(conn, "INSERT INTO blocker VALUES (1)")
    with pytest.raises(Exception, match="FOREIGN KEY"), old_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0011",)]
    assert _rows(old_engine, "SELECT count(*) FROM client") == [(3,)]
    assert _rows(old_engine, "SELECT client_name FROM project WHERE id = 1") == [("",)]
    assert _rows(old_engine, "SELECT client_id FROM document ORDER BY id") == [
        (1,),
        (None,),
        (2,),
        (3,),
    ]
    with old_engine.begin() as conn:  # after the cause is removed a retry works
        _sql(conn, "DROP TABLE blocker")
    init_db(old_engine)
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0012",)]


def test_r7_going_back_is_not_supported(old_engine):
    init_db(old_engine)
    with old_engine.begin() as conn, pytest.raises(NotImplementedError):
        command.downgrade(alembic_config(conn), "0011")


def test_r7_an_empty_database_upgrades(tmp_path):
    engine = make_engine(tmp_path / "empty.db")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0011")
    init_db(engine)
    assert _rows(engine, "SELECT count(*) FROM document") == [(0,)]
    assert "client" not in inspect(engine).get_table_names()
    engine.dispose()


def test_r7_a_new_database_never_has_client_tables(session):
    tables = set(inspect(session.get_bind()).get_table_names())
    assert not tables & {"client", "client_project", "client_authority"}


def test_r2_a_new_letter_stores_the_projects_client_text_on_the_letter(session, world):
    """The client name in the letter comes from project.client, stored at send time."""
    doc = sending.send(session, world.draft)
    assert doc.client_name == "Acme Ltd"


def test_r2_the_stored_client_name_does_not_follow_later_project_edits(session, world):
    """A saved letter keeps its client name when the project's Client changes."""
    doc = sending.send(session, world.draft)
    world.project.client_name = "Changed Later"
    session.commit()
    session.refresh(doc)
    assert doc.client_name == "Acme Ltd"


def test_r2_a_project_with_an_empty_client_gives_an_empty_letter_client(session, world):
    """A project without Client text files the letter with no client name."""
    world.project.client_name = ""
    doc = sending.send(session, world.draft)
    assert doc.client_name == ""
