"""Acceptance tests for "recipients replace authorities" (docs/features/recipient-replaces-authority).

No test here needs Microsoft Word: letters are HTML with a fake PDF engine, or
Word letters with a fake converter.
"""

import datetime as dt
import io
import re
import shutil
from pathlib import Path

import pytest
import streamlit as st
from alembic import command
from docx import Document as WordDocument
from openpyxl import Workbook
from sqlalchemy import inspect, select, text
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine
from secretary.db.models import Document, Invoice
from secretary.db.session import alembic_config, data_dir
from secretary.services import (
    archive,
    custom_fields,
    directory,
    documents,
    sending,
    transfer,
    variables,
)
from secretary.services import message_types as mts
from secretary.services.letter_style import load_style

UI = Path(secretary.ui.__file__).parent
PAGES = UI / "pages"
TODAY = dt.date(2026, 12, 4)
HTML_LETTER = b"<html><body><p>{{ ref }}</p><div>{{ recipient }}</div><div>{{ body }}</div></body></html>"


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


def _word_letter(*paragraphs: str) -> bytes:
    """A Word letter: the text goes first (a letter needs {{ body }}), then these."""
    letter = WordDocument()
    for paragraph in ("{{ body }}", *paragraphs):
        letter.add_paragraph(paragraph)
    buffer = io.BytesIO()
    letter.save(buffer)
    return buffer.getvalue()


def _word_text(path) -> str:
    """The paragraphs of a filled letter made with _word_letter, without the text."""
    return "\n".join(p.text for p in WordDocument(str(path)).paragraphs[1:])


@pytest.fixture
def world(session, monkeypatch):
    """A project, a recipient with a two-line address and a message type."""
    _fake_pdf(monkeypatch)
    mts.store_letter_template("en", HTML_LETTER, "html")
    project = directory.create_project(session, "Tower", "R18")
    recipient = directory.create_recipient(session, "SEWA", "PO Box 1\nSharjah")
    mt = mts.create_message_type(session, "NOC", "en")
    mts.update_template_texts(
        session, mt.templates[0], "NOC {{ project.name }}", "Dear {{ recipient.name }}"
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


def _documents(session) -> int:
    return len(session.scalars(select(Document)).all())


def _counter(session) -> int:
    return (
        session.scalar(
            text("SELECT coalesce(max(last_value), 0) FROM project_ref_sequence")
        )
        or 0
    )


def _nothing_used(session):
    assert _documents(session) == 0
    assert _counter(session) == 0


# ---- R1: the upgrade -------------------------------------------------------------


def _sql(conn, sql: str, **params) -> None:
    conn.execute(text(sql), params)


def _database_at_0012(engine) -> None:
    """Two recipients (one archived, one Arabic), links, hidden contacts, letters
    and the owner's own field called authority_code."""
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0012")
        _sql(
            conn,
            "INSERT INTO message_type (id, name, tracked_as_invoice, default_cc, "
            "ref_format, ref_scope, archived, created_at) "
            "VALUES (1, 'NOC', 1, '', '', 'continuous', 0, '2026-01-01')",
        )
        _sql(
            conn,
            "INSERT INTO custom_field_def (scope, owner_id, key, label, field_type, "
            "required, \"default\", options, position) VALUES ('project', 0, "
            "'authority_code', 'Authority code', 'text', 0, '', '[]', 0)",
        )
        _sql(
            conn,
            "INSERT INTO project (id, name, code, notes, status, custom_values, "
            "archived, created_at, client_name) VALUES (1, 'Tower', 'R1', '', "
            "'active', '{\"authority_code\": \"AC-7\"}', 0, '2026-01-01', 'Acme')",
        )
        for rid, name, address, archived in (
            (1, "هيئة الكهرباء", "دبي\nص.ب 1", 0),
            (2, "SEWA", "PO Box 1", 1),
        ):
            _sql(
                conn,
                "INSERT INTO authority (id, name, address, archived, created_at) "
                "VALUES (:i, :n, :a, :r, '2026-01-01')",
                i=rid,
                n=name,
                a=address,
                r=archived,
            )
        _sql(conn, "INSERT INTO project_authority VALUES (1, 1)")
        _sql(conn, "INSERT INTO project_authority VALUES (1, 2)")
        for cid, authority, name, title, email in (
            (1, 1, "Sam", "Chief", "sam@x.com"),
            (2, 2, "", "Clerk", ""),
        ):
            _sql(
                conn,
                "INSERT INTO contact (id, authority_id, name, title, email, archived, "
                "created_at) VALUES (:i, :a, :n, :t, :e, 0, '2026-01-01')",
                i=cid,
                a=authority,
                n=name,
                t=title,
                e=email,
            )
        for did, authority in ((1, 1), (2, None)):
            _sql(
                conn,
                "INSERT INTO document (id, ref, message_type_id, client_name, "
                "project_id, authority_id, language, doc_date, params, subject, body, "
                "to_addresses, cc_addresses, bcc_address, official, status, error, "
                "docx_file, pdf_file, created_at) VALUES (:i, :r, 1, 'Acme', 1, :a, "
                "'en', '2026-01-02', '{\"amount\": \"5\"}', 'Old subject', 'Body', "
                "'[\"s@x.com\"]', '[]', '', 1, 'sent', '', '', '', "
                "'2026-01-02 10:00:00')",
                i=did,
                r=f"SRM/R1/00{did}",
                a=authority,
            )
        _sql(
            conn,
            "INSERT INTO invoice (id, document_id, amount, due_date, created_at) "
            "VALUES (7, 1, '5', '2099-02-01', '2026-01-02')",
        )
        _sql(conn, "INSERT INTO document_contact VALUES (1, 1)")
        _sql(conn, "INSERT INTO document_contact VALUES (2, 2)")


def _rows(engine, sql: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql))]


_RECIPIENTS = "SELECT id, name, address, archived, created_at FROM {} ORDER BY id"
_DOCUMENTS = (
    "SELECT id, ref, message_type_id, client_name, project_id, {}, language, "
    "doc_date, params, subject, body, to_addresses, status, created_at "
    "FROM document ORDER BY id"
)


@pytest.fixture
def old_engine(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    _database_at_0012(engine)
    yield engine
    engine.dispose()


def test_r1_the_upgrade_keeps_every_id_and_value(old_engine):
    recipients = _rows(old_engine, _RECIPIENTS.format("authority"))
    links = _rows(old_engine, "SELECT * FROM project_authority ORDER BY 2")
    documents_before = _rows(old_engine, _DOCUMENTS.format("authority_id"))
    contacts = _rows(old_engine, "SELECT * FROM contact ORDER BY id")
    field = _rows(old_engine, "SELECT key, label FROM custom_field_def")
    values = _rows(old_engine, "SELECT custom_values FROM project")
    init_db(old_engine)
    assert _rows(old_engine, _RECIPIENTS.format("recipient")) == recipients
    assert recipients[0][1] == "هيئة الكهرباء" and recipients[1][3] == 1
    assert _rows(old_engine, "SELECT * FROM project_recipient ORDER BY 2") == links
    assert _rows(old_engine, _DOCUMENTS.format("recipient_id")) == documents_before
    assert _rows(old_engine, "SELECT * FROM contact ORDER BY id") == contacts
    assert _rows(old_engine, "SELECT * FROM document_contact ORDER BY 1") == [
        (1, 1),
        (2, 2),
    ]
    assert _rows(old_engine, "SELECT key, label FROM custom_field_def") == field
    assert _rows(old_engine, "SELECT custom_values FROM project") == values
    assert _rows(old_engine, "PRAGMA foreign_key_check") == []
    assert _rows(old_engine, "PRAGMA integrity_check") == [("ok",)]


def test_r1_new_names_are_in_place_and_the_old_ones_are_gone(old_engine):
    init_db(old_engine)
    inspector = inspect(old_engine)
    tables = set(inspector.get_table_names())
    assert {"recipient", "project_recipient", "contact", "document_contact"} <= tables
    assert not tables & {"authority", "project_authority"}
    assert {c["name"] for c in inspector.get_columns("project_recipient")} == {
        "project_id",
        "recipient_id",
    }
    columns = {c["name"] for c in inspector.get_columns("document")}
    assert "recipient_id" in columns and "authority_id" not in columns
    indexes = {i["name"] for i in inspector.get_indexes("document")}
    assert "ix_document_recipient" in indexes and "ix_document_authority" not in indexes
    # the hidden contact rows now point at the renamed table
    keys = inspector.get_foreign_keys("contact")
    assert [k["referred_table"] for k in keys] == ["recipient"]
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0015",)]


def test_r1_start_up_makes_a_backup_first(old_engine, tmp_path):
    init_db(old_engine)
    backup = tmp_path / "old.db.before-0015.bak"
    assert backup.exists()
    copy = make_engine(backup)
    assert _rows(copy, "SELECT count(*) FROM authority") == [(2,)]
    copy.dispose()


def test_r1_a_failure_inside_the_upgrade_leaves_0012_intact_and_a_retry_works(
    old_engine,
):
    with old_engine.begin() as conn:  # makes the second rename fail
        _sql(conn, "CREATE TABLE project_recipient (x INTEGER)")
    with (
        pytest.raises(Exception, match="project_recipient"),
        old_engine.begin() as conn,
    ):
        command.upgrade(alembic_config(conn), "head")
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0012",)]
    tables = set(inspect(old_engine).get_table_names())
    assert "authority" in tables and "recipient" not in tables
    assert _rows(old_engine, "SELECT count(*) FROM authority") == [(2,)]
    with old_engine.begin() as conn:  # after the cause is removed a retry works
        _sql(conn, "DROP TABLE project_recipient")
    init_db(old_engine)
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0015",)]
    assert _rows(old_engine, "SELECT count(*) FROM recipient") == [(2,)]


def test_r1_going_back_is_not_supported(old_engine):
    init_db(old_engine)
    with old_engine.begin() as conn, pytest.raises(NotImplementedError):
        command.downgrade(alembic_config(conn), "0012")


def test_r1_empty_and_new_databases_work(tmp_path):
    engine = make_engine(tmp_path / "empty.db")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0012")
    init_db(engine)
    assert _rows(engine, "SELECT count(*) FROM recipient") == [(0,)]
    engine.dispose()
    fresh = make_engine(tmp_path / "fresh.db")
    init_db(fresh)
    tables = set(inspect(fresh).get_table_names())
    assert "recipient" in tables and "authority" not in tables
    fresh.dispose()


def test_r1_an_old_database_from_before_0012_goes_through_in_one_start(tmp_path):
    engine = make_engine(tmp_path / "older.db")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0008")
    init_db(engine)
    assert _rows(engine, "SELECT version_num FROM alembic_version") == [("0015",)]
    assert (tmp_path / "older.db.before-0015.bak").exists()
    engine.dispose()


# ---- R1: no "authority" anywhere the owner can read ---------------------------------


def _visible(at) -> str:
    """Every text the owner can read on the page, in lower case."""
    parts = []
    for kind in (
        "title",
        "header",
        "subheader",
        "caption",
        "markdown",
        "text",
        "info",
        "warning",
        "success",
        "error",
    ):
        parts += [str(e.value) for e in getattr(at, kind)]
    for kind in (
        "button",
        "checkbox",
        "radio",
        "selectbox",
        "multiselect",
        "text_input",
        "text_area",
        "date_input",
        "number_input",
        "expander",
        "tabs",
    ):
        for widget in getattr(at, kind):
            parts.append(str(widget.label))
            parts += [str(o) for o in getattr(widget, "options", [])]
    parts += [e.proto.label for e in at.get("download_button")]
    for frame in at.dataframe:
        parts += [str(c) for c in frame.value.columns]
        parts += [str(v) for v in frame.value.to_numpy().flatten()]
    return "\n".join(parts).lower()


def _seed_for_pages(session, monkeypatch):
    _fake_pdf(monkeypatch)
    mts.store_letter_template("en", HTML_LETTER, "html")
    project = directory.create_project(session, "Tower", "R18")
    recipient = directory.create_recipient(session, "SEWA", "PO Box 1")
    directory.set_links(recipient, projects=[project])
    mt = mts.create_message_type(session, "NOC", "en")
    mts.update_template_texts(
        session, mt.templates[0], "NOC {{ project.name }}", "Dear {{ recipient.name }}"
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
    sending.send(session, draft)


@pytest.mark.parametrize(
    "name",
    [
        "send",
        "timeline",
        "send_log",
        "invoices",
        "project_fields",
        "message_types",
        "settings",
    ],
)
def test_r1_no_page_says_authority(session, monkeypatch, name):
    _seed_for_pages(session, monkeypatch)
    at = AppTest.from_file(str(PAGES / f"{name}.py"), default_timeout=60).run()
    assert not at.exception
    assert "authorit" not in _visible(at)


def _directory_page(tab):
    at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=30)
    at.session_state["directory_page_tab"] = tab
    return at


def test_r1_no_directory_tab_dialog_form_or_table_says_authority(session, monkeypatch):
    _seed_for_pages(session, monkeypatch)
    for tab, new_button, pick in (
        ("Projects", "add_project", "edit_pick_project_0_False"),
        ("Recipients", "add_recipient", "edit_pick_recipient_0_False"),
        ("Import / export (Excel)", None, None),
    ):
        at = _directory_page(tab).run()
        assert not at.exception
        assert "authorit" not in _visible(at)
        assert "recipient" in _visible(at)  # the helper does see the page's text
        if new_button:
            at.button(key=new_button).click().run()
            assert not at.exception
            assert "authorit" not in _visible(at)
            at = _directory_page(tab)
            at.session_state[pick] = 1
            at.run()
            assert not at.exception
            assert "authorit" not in _visible(at)
            assert not at.multiselect  # no link pickers any more


def test_r1_the_send_page_has_no_quick_add_and_does_not_say_authority(
    session, monkeypatch
):
    _seed_for_pages(session, monkeypatch)
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=60).run()
    at.selectbox(key="send_recipient").select(1).run()
    assert not at.exception
    text_seen = _visible(at)
    assert "authorit" not in text_seen
    assert "add a new recipient or project" not in text_seen


def test_r1_no_visible_source_text_says_authority():
    """Help texts and messages are not all on a page at once, so read the code."""
    bad = [
        f"{path.name}:{number}: {line.strip()}"
        for path in sorted(UI.rglob("*.py"))
        for number, line in enumerate(path.read_text("utf-8").splitlines(), 1)
        if re.search("authorit", line, re.IGNORECASE)
    ]
    assert bad == []


def test_r1_the_sidebar_page_is_called_projects_and_recipients():
    source = (UI / "app.py").read_text("utf-8")
    assert 'title="Projects and recipients"' in source
    assert "pages/directory.py" in source
    assert "lient" not in source and "uthorit" not in source
    assert (PAGES / "directory.py").exists() and not (PAGES / "clients.py").exists()
    at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=30).run()
    assert [t.value for t in at.title] == ["Projects and recipients"]


# ---- R2: a recipient is a name and an address ---------------------------------------


def test_r2_a_recipient_has_a_name_an_address_and_an_engineer(session):
    recipient = directory.create_recipient(session, " هيئة ", " دبي\nص.ب 1 ")
    assert (recipient.name, recipient.address) == ("هيئة", "دبي\nص.ب 1")
    columns = {c["name"] for c in inspect(session.get_bind()).get_columns("recipient")}
    assert columns == {"id", "name", "address", "engineer", "archived", "created_at"}


@pytest.mark.parametrize("name", ["", "   ", "ـ"])
def test_r2_an_empty_name_is_refused_with_a_clear_message(session, name):
    with pytest.raises(ValueError, match="Recipient name is required."):
        directory.create_recipient(session, name)
    assert directory.list_recipients(session, include_archived=True) == []


def test_r2_a_duplicate_name_is_refused_even_when_archived(session):
    first = directory.create_recipient(session, "Dubai Municipality")
    directory.set_archived(session, first, True)
    for clash in ("dubai municipality", " DUBAI MUNICIPALITY "):
        with pytest.raises(
            ValueError,
            match=r"A recipient named '.*' already exists \(it may be archived\)\.",
        ):
            directory.create_recipient(session, clash)


def test_r2_the_page_form_for_a_new_recipient_asks_only_for_the_basics(session):
    session.commit()
    at = _directory_page("Recipients")
    at.run()
    assert at.info and "No recipients yet" in at.info[0].value
    at.button(key="add_recipient").click().run()
    assert [t.label for t in at.text_input] == ["Recipient name", "Engineer name"]
    assert [t.label for t in at.text_area] == [
        "Address lines (printed under the name in letters)"
    ]
    assert not at.multiselect
    next(b for b in at.button if b.label == "Add recipient").click().run()
    assert any("Recipient name is required." in e.value for e in at.error)


def test_r2_a_used_recipient_can_only_be_archived_even_by_a_hidden_contact(
    session, world
):
    from secretary.db.models import Contact, document_contact

    sending.send(session, world.draft)
    with pytest.raises(ValueError, match="Archive it instead"):
        directory.delete_recipient(session, world.recipient)
    other = directory.create_recipient(session, "Other")
    contact = Contact(authority_id=other.id, title="Clerk")
    session.add(contact)
    session.flush()
    doc = session.scalars(select(Document)).one()
    session.execute(
        document_contact.insert().values(document_id=doc.id, contact_id=contact.id)
    )
    with pytest.raises(ValueError, match="Archive it instead") as error:
        directory.delete_recipient(session, other)
    assert "contact" not in str(error.value).lower()


def test_r2_an_unused_recipient_goes_with_its_hidden_contacts(session):
    from secretary.db.models import Contact

    recipient = directory.create_recipient(session, "Unused")
    session.add(Contact(authority_id=recipient.id, title="Clerk"))
    session.flush()
    directory.delete_recipient(session, recipient)
    assert session.scalars(select(Contact)).all() == []


# ---- R3: contacts are hidden, not deleted --------------------------------------------


def test_r3_the_old_letters_open_in_send_log_timeline_and_invoices(
    old_engine, tmp_path
):
    init_db(old_engine)
    old_engine.dispose()
    # the pages open the database in the data folder: put the upgraded one there
    shutil.copy(tmp_path / "old.db", data_dir() / "secretary.db")
    st.cache_resource.clear()
    for name in ("send_log", "timeline", "invoices"):
        at = AppTest.from_file(str(PAGES / f"{name}.py"), default_timeout=60).run()
        assert not at.exception, name
        table = at.dataframe[0].value
        assert "SRM/R1/001" in set(table["Ref"])
        assert "Contacts" not in table.columns
        if name != "invoices":
            assert "Recipient" in table.columns
            row = table[table["Ref"] == "SRM/R1/001"].iloc[0]
            assert (row["Recipient"], row["To"]) == ("هيئة الكهرباء", "s@x.com")
            second = table[table["Ref"] == "SRM/R1/002"].iloc[0]
            assert (second["Recipient"], second["To"]) == ("", "s@x.com")
    log = AppTest.from_file(str(PAGES / "send_log.py"), default_timeout=60).run()
    shown = " ".join(m.value for m in log.markdown)
    assert "To:" in shown and "Contacts" not in shown


def test_r3_create_a_letter_has_no_contact_picker(session, monkeypatch):
    _seed_for_pages(session, monkeypatch)
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=60).run()
    assert not at.multiselect
    assert "contact" not in _visible(at)


def test_r3_no_contact_functions_or_columns_remain():
    for name in (
        "create_contact",
        "update_contact",
        "list_contacts",
        "delete_contact",
        "contact_label",
        "contact_choices",
        "create_authority",
        "list_authorities",
    ):
        assert not hasattr(directory, name)
    assert not hasattr(documents, "recipient_block")
    assert "Contacts" not in transfer.SHEETS
    assert not hasattr(sending.Draft, "contacts")


# ---- R4: template fields ---------------------------------------------------------------


def test_r4_the_reference_lists_the_recipient_fields_only():
    names = [v.name for v in variables.VARIABLES]
    assert [
        "recipient.name",
        "recipient.address",
        "recipient.engineer",
        "recipient",
    ] == [n for n in names if n.startswith("recipient")]
    assert not [n for n in names if n.startswith(("authority", "contact"))]
    rows = variables.reference_rows([])
    listed = " ".join(r["Variable"] for r in rows)
    assert "authority" not in listed and "contact" not in listed
    assert "{{ recipient.address }}" in listed
    sheet = variables.to_xlsx(rows)
    assert b"authority" not in sheet and b"contacts" not in sheet


def test_r4_the_old_name_is_reserved_and_allowed_but_not_listed():
    assert "authority" in variables.ALIASES
    assert "authority" in variables.BUILT_IN_NAMES
    for place in variables.PLACES:
        assert "authority" in variables.allowed_names(place, invoice=False)
    assert "contact" not in variables.allowed_names("letter", invoice=True)


def test_r4_authority_prints_the_same_as_recipient_in_word_html_subject_and_text(
    session, world, monkeypatch
):
    both = (
        "{{ recipient.name }}|{{ authority.name }}|{{ recipient.address }}|"
        "{{ authority.address }}|{{ recipient }}|{{ authority }}"
    )
    mts.update_template_texts(session, world.mt.templates[0], both, both)
    mts.store_letter_template("en", _word_letter(both), "docx")
    _fake_word(monkeypatch)
    doc = sending.send(session, world.draft)
    block = "SEWA\nPO Box 1\nSharjah"
    expected = f"SEWA|SEWA|PO Box 1\nSharjah|PO Box 1\nSharjah|{block}|{block}"
    assert doc.body == expected
    assert doc.subject == " ".join(expected.split())
    assert _word_text(archive.absolute(doc.docx_file)) == expected

    mts.store_letter_template("en", _html_both(both), "html")
    html_doc = sending.send(session, world.draft, allow_duplicate=True)
    html = archive.absolute(html_doc.docx_file).read_text("utf-8")
    assert "SEWA|SEWA|PO Box 1<br>Sharjah|PO Box 1<br>Sharjah|" in html
    assert (
        html.count("SEWA<br>PO Box 1<br>Sharjah") == 4
    )  # twice in the letter, twice in its text


def _html_both(both: str) -> bytes:
    return f"<html><body><p>{both}</p><div>{{{{ body }}}}</div></body></html>".encode()


def test_r4_a_letter_without_a_recipient_prints_empty_text_never_an_error(
    session, world, monkeypatch
):
    text_all = "[{{ recipient }}][{{ recipient.name }}][{{ recipient.address }}]"
    mts.store_letter_template("en", _word_letter(text_all), "docx")
    _fake_word(monkeypatch)
    world.draft.recipient = None
    doc = sending.send(session, world.draft)
    assert _word_text(archive.absolute(doc.docx_file)) == "[][][]"
    assert doc.recipient_id is None


def test_r4_if_recipient_is_false_without_one(session, world):
    world.mt.templates[
        0
    ].body_template = (
        "{% if recipient %}To {{ recipient.name }}{% else %}Nobody{% endif %}"
    )
    assert sending.render(session, world.draft, "R").body == "To SEWA"
    world.draft.recipient = None
    assert sending.render(session, world.draft, "R").body == "Nobody"


@pytest.mark.parametrize(
    "field",
    [
        "{{ contact.title }}",
        "{{ contact.name }}",
        "{{ contacts }}",
        "{{ recipient.title }}",
        "{{ recipient.email }}",
    ],
)
def test_r4_old_contact_fields_stop_a_letter_before_anything_is_used(
    session, world, field
):
    mts.store_letter_template(
        "en", f"<p>{field}</p><div>{{{{ body }}}}</div>".encode(), "html"
    )
    with pytest.raises(ValueError, match="(?i)unknown placeholder"):
        sending.send(session, world.draft)
    _nothing_used(session)


@pytest.mark.parametrize("field", ["{{ contact.title }}", "{{ contacts }}"])
def test_r4_a_message_text_with_contact_fields_is_not_ready_to_send(
    session, world, field
):
    world.mt.templates[0].body_template = f"Dear {field}"
    with pytest.raises(ValueError, match="unknown placeholders: contact"):
        sending.send(session, world.draft)
    _nothing_used(session)


def test_r4_a_word_letter_with_a_contact_field_stops_with_a_message(
    session, world, monkeypatch
):
    mts.store_letter_template("en", _word_letter("{{ contact.name }}"), "docx")
    _fake_word(monkeypatch)
    with pytest.raises(ValueError, match="contact"):
        sending.send(session, world.draft)
    _nothing_used(session)


def test_r4_text_methods_on_the_block_stop_clearly_but_filters_work(session, world):
    world.mt.templates[0].body_template = "{{ recipient.split('x') }}"
    with pytest.raises(ValueError):
        sending.render(session, world.draft, "R")
    world.mt.templates[
        0
    ].body_template = "{{ recipient | upper }}/{{ recipient.name | replace('S', 'Z') }}"
    body = sending.render(session, world.draft, "R").body
    assert body == "SEWA\nPO BOX 1\nSHARJAH/ZEWA"


def test_r4_an_ampersand_stays_right_in_texts_after_a_word_letter_was_made(
    session, world, monkeypatch
):
    recipient = directory.create_recipient(session, "A & B <Ltd>", "x")
    mts.store_letter_template("en", _word_letter("{{ recipient }}"), "docx")
    mts.update_template_texts(
        session,
        world.mt.templates[0],
        "To {{ recipient.name }}",
        "{{ recipient.name }}",
    )
    _fake_word(monkeypatch)
    world.draft.recipient = recipient
    first = sending.send(session, world.draft)
    assert _word_text(archive.absolute(first.docx_file)) == "A & B <Ltd>\nx"
    assert first.subject == "To A & B <Ltd>"
    later = sending.render(session, world.draft, "R")
    assert (later.subject, later.body) == ("To A & B <Ltd>", "A & B <Ltd>")


def test_r4_html_letters_escape_the_recipient_and_keep_the_lines(session, world):
    recipient = directory.create_recipient(session, "A & B <Ltd>", "L1\nL2 & L3")
    world.draft.recipient = recipient
    doc = sending.send(session, world.draft)
    html = archive.absolute(doc.docx_file).read_text("utf-8")
    assert "A &amp; B &lt;Ltd&gt;<br>L1<br>L2 &amp; L3" in html


def test_r4_arabic_recipient_keeps_working_in_word_and_html(
    session, world, monkeypatch
):
    recipient = directory.create_recipient(session, "هيئة الكهرباء", "دبي\nص.ب 1")
    world.draft.recipient = recipient
    html_doc = sending.send(session, world.draft)
    assert "هيئة الكهرباء<br>دبي<br>ص.ب 1" in archive.absolute(
        html_doc.docx_file
    ).read_text("utf-8")
    mts.store_letter_template("en", _word_letter("{{ recipient }}"), "docx")
    _fake_word(monkeypatch)
    word_doc = sending.send(session, world.draft, allow_duplicate=True)
    assert (
        _word_text(archive.absolute(word_doc.docx_file)) == "هيئة الكهرباء\nدبي\nص.ب 1"
    )


def test_r4_the_samples_and_the_style_preview_use_recipient_fields(
    session, world, tmp_path
):
    world.mt.templates[
        0
    ].body_template = "{{ recipient.name }} / {{ authority.address }}"
    result = mts.render_sample(session, world.mt, world.mt.templates[0], tmp_path / "s")
    assert result.body == "Sample Recipient / PO Box 1\nSample City"
    files, _note = mts.render_style_preview(
        session, "en", load_style(session, "en"), tmp_path / "p"
    )
    assert files.pdf_path.exists()
    from secretary.services import cover

    note = cover.render_cover_note("en", cover._sample_context("en"))
    assert note.startswith("Dear Sample Recipient,")


def test_r4_the_default_email_notes_use_the_recipient_name_and_old_notes_stay():
    from secretary.services import cover

    assert "{{ recipient.name }}" in cover.DEFAULTS["en"]
    assert "{{ recipient.name }}" in cover.DEFAULTS["ar"]
    assert "contact" not in cover.DEFAULTS["en"] + cover.DEFAULTS["ar"]
    cover._path().write_text('{"en": "Hello {{ contact.name }}"}', encoding="utf-8")
    assert cover.get_cover_note("en") == "Hello {{ contact.name }}"  # not rewritten
    with pytest.raises(ValueError, match="Unknown placeholders: contact"):
        cover.save_cover_note("en", "Hello {{ contact.name }}")


def test_r4_the_settings_note_help_names_the_recipient():
    at = AppTest.from_file(str(PAGES / "settings.py"), default_timeout=60).run()
    captions = " ".join(c.value for c in at.caption)
    assert "{{ recipient.name }}" in captions and "contact" not in captions


def test_r4_the_owners_authority_code_field_is_not_touched(session, world):
    custom_fields.create_definition(session, "project", "Authority code", "text")
    world.project.custom_values = {"authority_code": "AC-7"}
    world.mt.templates[0].body_template = "{{ project.authority_code }}"
    assert sending.render(session, world.draft, "R").body == "AC-7"
    assert "authority_code" in {
        d.key for d in custom_fields.list_definitions(session, "project")
    }


# ---- R5: the directory page ------------------------------------------------------------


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


def test_r5_the_page_has_the_three_tabs():
    at = _directory_page("Projects").run()
    assert [t.label for t in at.tabs] == [
        "Projects",
        "Recipients",
        "Import / export (Excel)",
    ]


def test_r5_the_tables_show_no_link_columns(session):
    project = directory.create_project(session, "Tower", "R18")
    recipient = directory.create_recipient(session, "SEWA")
    directory.set_links(project, recipients=[recipient])
    session.commit()
    projects = _directory_page("Projects").run().dataframe[0].value
    recipients = _directory_page("Recipients").run().dataframe[0].value
    assert "Recipients" not in projects.columns
    assert "Projects" not in recipients.columns


def test_r5_the_page_imports_an_old_workbook_and_shows_one_note(session):
    session.commit()
    at = _directory_page("Import / export (Excel)").run()
    old = _book(
        Projects=[["Name", "Code"], ["Tower", "R18"]],
        Authorities=[["Name", "Address", "Projects"], ["SEWA", "PO Box 1", "Tower"]],
        Authority_contacts=[
            ["Authority", "Name", "Title", "Email"],
            ["SEWA", "S", "C", ""],
        ],
        Contacts=[["Name"], ["Sam"]],
    )
    at.get("file_uploader")[0].upload(
        "old.xlsx",
        old,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    at.run()
    next(b for b in at.button if b.label == "Import").click().run()
    assert not at.exception and not at.error
    message = " ".join(s.value for s in at.success)
    assert "recipients: 1 added" in message
    assert message.count(transfer.OLD_CONTACTS_NOTE) == 1
    recipients = _directory_page("Recipients").run().dataframe[0].value
    assert list(recipients["Name"]) == ["SEWA"]
    session.expire_all()
    sewa = directory.list_recipients(session)[0]
    assert [p.name for p in sewa.projects] == ["Tower"]  # the link was stored


# ---- R6: no email choice yet ---------------------------------------------------------------


def test_r6_the_settings_page_still_has_the_email_settings():
    at = AppTest.from_file(str(PAGES / "settings.py"), default_timeout=60).run()
    assert not at.exception
    subheaders = [s.value for s in at.subheader]
    assert "Email (SMTP)" in subheaders and "Email password" in subheaders
    assert "Sender address" in [t.label for t in at.text_input]


def test_r6_creating_a_letter_gives_a_pdf_with_no_addresses(session, world):
    doc = sending.send(session, world.draft)
    assert (doc.status, doc.to_addresses, doc.cc_addresses) == ("generated", [], [])
    assert doc.recipient_id == world.recipient.id
    invoices = session.scalars(select(Invoice)).all()
    assert invoices == []  # NOC is not an invoice type


def test_r6_the_email_code_is_kept_and_takes_plain_addresses(
    session, world, monkeypatch
):
    world.draft.send_email = True
    world.draft.to = []
    with pytest.raises(ValueError, match="Enter at least one email address."):
        sending.render(session, world.draft, "R")
    world.draft.to = ["not-an-address"]
    with pytest.raises(ValueError, match="To: 'not-an-address' is not a valid email"):
        sending.render(session, world.draft, "R")
    directory.set_archived(session, world.recipient, True)
    with pytest.raises(ValueError, match="The recipient 'SEWA' is archived."):
        sending.render(session, world.draft, "R")


# ---- independent QA additions ----------------------------------------------------------------


def test_qa_r3_the_exported_workbook_has_no_contacts_or_authority_sheet(session):
    """R3: the Excel workbook has no Contacts sheet or column."""
    from openpyxl import load_workbook

    project = directory.create_project(session, "Tower", "R18")
    recipient = directory.create_recipient(
        session, "هيئة الكهرباء", "PO Box 1\nSharjah"
    )
    directory.set_links(recipient, projects=[project])
    session.commit()
    book = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    assert book.sheetnames == ["Projects", "Recipients", "Message types"]
    headers = " ".join(
        str(c.value) for ws in book for row in ws.iter_rows(max_row=1) for c in row
    ).lower()
    assert "contact" not in headers and "authorit" not in headers
    rows = list(book["Recipients"].iter_rows(min_row=2, values_only=True))
    assert rows[0][0] == "هيئة الكهرباء" and rows[0][-1] == "Tower"


def test_qa_r5_an_exported_workbook_imports_back_into_recipients(session):
    """R5: nothing is lost on an export then import round trip."""
    directory.create_recipient(session, "SEWA", "PO Box 1")
    session.commit()
    content = transfer.export_workbook(session)
    report = transfer.import_workbook(session, content)
    session.commit()
    assert [r.name for r in directory.list_recipients(session)] == ["SEWA"]
    assert report is not None


def test_qa_r5_deleting_recipients_one_by_one_keeps_the_used_one(session, world):
    """R5: delete rules for recipients work as before (used ones are refused)."""
    sending.send(session, world.draft)
    spare = directory.create_recipient(session, "Spare")
    session.commit()
    with pytest.raises(ValueError):
        directory.delete_recipient(session, world.recipient)
    directory.delete_recipient(session, spare)
    session.commit()
    assert [r.name for r in directory.list_recipients(session)] == ["SEWA"]


def test_qa_r6_create_a_letter_offers_only_creating_the_letter(session, monkeypatch):
    """R6: no send-by-email button and no email confirm box on Create a letter."""
    _seed_for_pages(session, monkeypatch)
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=60).run()
    assert not at.exception
    labels = [b.label.lower() for b in at.button] + [
        c.label.lower() for c in at.checkbox
    ]
    assert any("download softcopy" in label for label in labels)
    emails = [b for b in at.button if "email" in b.label.lower()]
    assert emails and all(b.disabled for b in emails)
    assert not [label for label in labels if "send" in label and "email" not in label]
    assert "email" not in " ".join(t.label.lower() for t in at.text_input)


def test_r4_a_filter_on_the_recipient_block_in_an_html_letter_stays_escaped():
    from jinja2 import Environment, select_autoescape

    from secretary.services.documents import _HtmlRecipientFields

    block = _HtmlRecipientFields("A & <B>", "L1 & x\nL2")
    env = Environment(autoescape=select_autoescape(default=True))
    out = env.from_string("{{ 'To: ' ~ recipient }}|{{ recipient | upper }}").render(
        recipient=block
    )
    assert "<br>" in out and "&lt;br&gt;" not in out
    assert "&amp;amp;" not in out
