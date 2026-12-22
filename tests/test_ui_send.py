"""The send screen end to end, with a fake SMTP server and no real Word."""

import json
from pathlib import Path

import pytest
import streamlit as st
from conftest import install_letters
from sqlalchemy import func, select
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import Document
from secretary.services import archive, directory, documents, smtp
from secretary.services import message_types as mts
from secretary.services.settings import SmtpSettings, save_smtp

PAGES = Path(secretary.ui.__file__).parent / "pages"


def _build(tmp_path, monkeypatch, smtp_server, invoice):
    handler, port = smtp_server
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))
    st.cache_resource.clear()
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    monkeypatch.setattr(documents, "word_available", lambda: True)
    monkeypatch.setattr(
        documents,
        "convert_to_pdf",
        lambda docx, pdf, timeout=0: (Path(pdf).write_bytes(b"%PDF"), Path(pdf))[1],
    )
    install_letters("en")
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        save_smtp(
            s,
            SmtpSettings(
                host="127.0.0.1",
                port=port,
                security="none",
                sender_address="me@test.com",
                bcc_address="archive@test.com",
            ),
        )
        client = directory.create_client(s, "Acme")
        directory.create_project(s, client, "Tower", "R18")
        authority = directory.create_authority(s, "SEWA", "PO Box 1")
        directory.create_contact(s, authority, "Plan Drawer", "Sam Carter", "sam@x.com")
        mt = mts.create_message_type(s, "NOC", "en", tracked_as_invoice=invoice)
        mts.update_template_texts(
            s, mt.templates[0], "NOC {{ project.name }}", "Dear {{ contact.name }}"
        )
    engine.dispose()
    return handler


@pytest.fixture
def app_data(tmp_path, monkeypatch, smtp_server):
    handler = _build(tmp_path, monkeypatch, smtp_server, invoice=True)
    yield handler, tmp_path
    st.cache_resource.clear()


@pytest.fixture
def plain_data(tmp_path, monkeypatch, smtp_server):
    handler = _build(tmp_path, monkeypatch, smtp_server, invoice=False)
    yield handler, tmp_path
    st.cache_resource.clear()


def _choose(at, authority=1, *contacts):
    """Pick the authority, then its contacts, as a user would."""
    at.selectbox(key="send_authority").select(authority).run()
    for contact in contacts:
        at.multiselect(key="send_contacts").select(contact)
    at.run()
    assert not at.exception


def _confirm_and_send(at, handler):
    """Send email asks for confirmation first; nothing goes out until it is given."""
    next(b for b in at.button if b.label == "Send email").click().run()
    assert not at.exception and not at.error
    assert handler.envelopes == []
    assert any("Yes, send now" == b.label for b in at.button)
    return next(b for b in at.button if b.label == "Yes, send now").click().run()


def _editor_args(at) -> dict:
    """What the page gave the letter editor (the box itself runs in a browser)."""
    return json.loads(at.get("component_instance")[0].proto.json_args)


def _send_once(handler):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception

    _choose(at, 1, 1)  # SEWA, then Sam (contact id 1)
    assert any("Enter the invoice amount" in i.value for i in at.info)

    at.text_input(key="amount0_1").input("1,500")
    at.run()
    assert not at.exception
    assert "Dear Sam Carter" in _editor_args(at)["html"]
    assert (
        next(t for t in at.text_input if t.label == "Subject line").value == "NOC Tower"
    )

    _confirm_and_send(at, handler)
    assert not at.exception and not at.error
    assert any("Reference SRM/R18/001" in s.value for s in at.success)
    assert len(handler.envelopes) == 1


def test_send_screen_end_to_end(app_data):
    handler, _ = app_data
    _send_once(handler)
    engine = make_engine()
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(Document)) == 1
        assert s.scalars(select(Document)).one().params["amount"] == "1500"
    engine.dispose()


def test_invoice_type_shows_amount_and_due_date_inputs(app_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    assert at.text_input(key="amount0_1").label == "Amount"
    assert any(d.label.startswith("Due date") for d in at.date_input)


def test_bad_invoice_amount_is_explained_not_sent(app_data):
    handler, _ = app_data
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at, 1, 1)
    at.text_input(key="amount0_1").input("-3")
    at.run()
    assert not at.exception
    assert any("more than zero" in i.value for i in at.info)
    assert not [b for b in at.button if b.label == "Send email"]  # page stops before it
    assert handler.envelopes == []


def test_plain_type_has_no_amount_input(plain_data):
    handler, _ = plain_data
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at, 1, 1)
    assert not [t for t in at.text_input if t.label == "Amount"]
    assert len(at.date_input) == 1  # only the letter date
    _confirm_and_send(at, handler)
    assert not at.exception and not at.error
    assert any("Reference SRM/R18/001" in s.value for s in at.success)
    assert len(handler.envelopes) == 1


def test_cancelling_the_confirmation_sends_nothing(plain_data):
    handler, _ = plain_data
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at, 1, 1)
    next(b for b in at.button if b.label == "Send email").click().run()
    shown = " ".join(m.value for m in at.markdown)
    assert "SEWA" in shown and "SRM/R18/001" in shown
    assert "Plan Drawer – Sam Carter <sam@x.com>" in shown.replace("\\", "")
    next(b for b in at.button if b.label == "Cancel").click().run()
    assert not at.exception
    assert not [b for b in at.button if b.label == "Yes, send now"]
    assert handler.envelopes == []


def test_only_create_the_pdf_archives_it_without_emailing(plain_data):
    handler, _ = plain_data
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    next(r for r in at.radio if r.label == "What do you want to do?").set_value(
        "Only create the PDF"
    )
    at.run()
    assert not [b for b in at.button if b.label == "Send email"]
    assert not [t for t in at.text_input if t.label.startswith("CC")]
    next(b for b in at.button if b.label == "Create PDF").click().run()
    assert not at.exception and not at.error
    assert any("PDF created and archived" in s.value for s in at.success)
    assert any(d.label == "Download the PDF" for d in at.get("download_button"))
    assert handler.envelopes == []
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert (doc.status, doc.ref) == ("generated", "SRM/R18/001")
    engine.dispose()


def test_not_ready_type_is_explained(app_data):
    mts.letter_path("en").unlink()
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    assert any("not ready" in w.value for w in at.warning)


def test_send_log_shows_the_sent_message(app_data):
    handler, _ = app_data
    _send_once(handler)
    at = AppTest.from_file(str(PAGES / "send_log.py"), default_timeout=30).run()
    assert not at.exception
    row = at.dataframe[0].value.iloc[0]
    assert row["Ref"] == "SRM/R18/001"
    assert (row["Authority"], row["Contacts"], row["To"]) == (
        "SEWA",
        "Plan Drawer – Sam Carter",
        "sam@x.com",
    )
    shown = " ".join(m.value for m in at.markdown)
    assert "SEWA" in shown and "Plan Drawer – Sam Carter" in shown


def test_invoice_dashboard_and_marking_paid(app_data):
    handler, _ = app_data
    _send_once(handler)
    at = AppTest.from_file(str(PAGES / "invoices.py"), default_timeout=30).run()
    assert not at.exception
    assert at.dataframe[0].value.iloc[0]["Amount"] == "1,500.00"
    assert at.metric[0].value == "1,500.00"  # outstanding

    next(b for b in at.button if b.label == "Mark as paid").click().run()
    assert not at.exception and not at.error
    assert any("marked as paid" in s.value for s in at.success)
    assert at.metric[0].value == "0.00"


def _add_authority_with_a_contact(name="DEWA"):
    engine = make_engine()
    with session_scope(engine) as s:
        other = directory.create_authority(s, name, "PO Box 2")
        directory.create_contact(s, other, "Clerk", "Lina Hart", "lina@y.com")  # id 2
        directory.create_contact(s, other, "Chief")  # id 3: no email
        directory.create_contact(s, other, "Retired", "", "old@y.com")  # id 4
        directory.set_archived(s, s.get(directory.Contact, 4), True)
    engine.dispose()


def test_any_authority_can_be_written_to_about_any_project(plain_data):
    """The client is only filed with the letter; it never limits the choices."""
    handler, _ = plain_data
    _add_authority_with_a_contact()
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    assert at.title[0].value == "Create a letter"
    assert at.selectbox(key="send_authority").value is None
    assert at.multiselect(key="send_contacts").disabled  # nothing to pick yet
    _choose(at, 2, 2)  # DEWA's Lina; the project belongs to Acme
    _confirm_and_send(at, handler)
    assert not at.error
    assert len(handler.envelopes) == 1
    assert "lina@y.com" in handler.envelopes[0].rcpt_tos
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert doc.client.name == "Acme"  # the project's only client is the default
        assert (doc.authority.name, [c.title for c in doc.contacts]) == (
            "DEWA",
            ["Clerk"],
        )
    engine.dispose()
    # and it can be changed or left out
    at2 = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    box = next(b for b in at2.selectbox if b.label == "Client (optional)")
    assert box.value == 1 and "Acme" in box.options


def test_the_contact_choice_lists_only_that_authoritys_active_contacts(plain_data):
    _add_authority_with_a_contact()
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    at.selectbox(key="send_authority").select(2).run()
    contacts = at.multiselect(key="send_contacts")
    assert contacts.options == ["Clerk – Lina Hart", "Chief"]  # not Retired, not Sam
    at.selectbox(key="send_authority").select(1).run()
    assert at.multiselect(key="send_contacts").options == ["Plan Drawer – Sam Carter"]


def test_changing_the_authority_clears_the_chosen_contacts(plain_data):
    _add_authority_with_a_contact()
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at, 1, 1)
    assert at.multiselect(key="send_contacts").value == [1]
    at.selectbox(key="send_authority").select(2).run()
    assert not at.exception
    assert at.multiselect(key="send_contacts").value == []


def test_an_email_needs_a_contact_and_every_contact_needs_an_email(plain_data):
    handler, _ = plain_data
    _add_authority_with_a_contact()
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert any("Choose at least one contact." in i.value for i in at.info)
    _choose(at, 2, 3)  # Chief has no email address
    assert any("Chief has no email address" in i.value for i in at.info)
    assert not [b for b in at.button if b.label == "Send email"]
    assert handler.envelopes == []
    engine = make_engine()
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(Document)) == 0
    engine.dispose()


def test_a_pdf_can_be_made_for_a_contact_without_an_email(plain_data):
    _add_authority_with_a_contact()
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    next(r for r in at.radio if r.label == "What do you want to do?").set_value(
        "Only create the PDF"
    )
    at.run()
    _choose(at, 2, 3)
    next(b for b in at.button if b.label == "Create PDF").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert (doc.status, doc.to_addresses) == ("generated", [])
        assert [c.title for c in doc.contacts] == ["Chief"]
    engine.dispose()


def test_quick_add_creates_an_authority_with_a_contact_and_selects_them(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()

    def fill(label, value):
        next(t for t in at.text_input if t.label == label).input(value)

    fill("Authority name", "Fire Dept")
    fill("Contact title (e.g. Plan Drawer)", "Inspector")
    fill("Contact name (optional)", "Omar")
    fill("Contact email (optional)", "omar@f.com")
    next(b for b in at.button if b.label == "Add authority").click().run()
    assert not at.exception and not at.error
    assert at.selectbox(key="send_authority").value == 2
    assert at.multiselect(key="send_contacts").value == [2]
    assert at.multiselect(key="send_contacts").options == ["Inspector – Omar"]


def test_quick_add_with_a_half_filled_contact_saves_nothing(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    next(t for t in at.text_input if t.label == "Authority name").input("Fire Dept")
    next(t for t in at.text_input if t.label == "Contact name (optional)").input("Omar")
    next(b for b in at.button if b.label == "Add authority").click().run()
    assert any("Title is required" in e.value for e in at.error)
    engine = make_engine()
    with session_scope(engine) as s:
        assert [a.name for a in directory.list_authorities(s)] == ["SEWA"]
    engine.dispose()


WORD = "Download the Word file to edit"


def test_preview_offers_the_word_file_for_editing(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at, 1, 1)
    assert not [d for d in at.get("download_button") if d.label == WORD]  # not yet
    next(b for b in at.button if b.label == "Preview PDF").click().run()
    assert not at.exception and not at.error
    assert any(d.label == WORD for d in at.get("download_button"))


def test_created_pdf_comes_with_a_word_file(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    next(r for r in at.radio if r.label == "What do you want to do?").set_value(
        "Only create the PDF"
    )
    at.run()
    next(b for b in at.button if b.label == "Create PDF").click().run()
    assert not at.exception and not at.error
    labels = [d.label for d in at.get("download_button")]
    assert "Download the PDF" in labels and WORD in labels


def test_html_letter_gets_a_word_copy_in_preview_and_send_log(plain_data, monkeypatch):
    """The server's letters are HTML: Word copies are made from them."""
    mts.store_letter_template(
        "en",
        b"<html><body><p>{{ ref }}</p><h2>{{ subject }}</h2><div>{{ body }}</div>"
        b"</body></html>",
        "html",
    )
    monkeypatch.setattr(documents, "html_pdf_available", lambda: True)
    monkeypatch.setattr(
        documents,
        "html_to_pdf",
        lambda html, pdf: (Path(pdf).write_bytes(b"%PDF"), Path(pdf))[1],
    )
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    next(r for r in at.radio if r.label == "What do you want to do?").set_value(
        "Only create the PDF"
    )
    at.run()
    _choose(at, 1, 1)
    next(b for b in at.button if b.label == "Create PDF").click().run()
    assert not at.exception and not at.error
    assert any(d.label == WORD for d in at.get("download_button"))
    log = AppTest.from_file(str(PAGES / "send_log.py"), default_timeout=30).run()
    assert not log.exception
    assert any(
        d.label == "Download Word file (to edit)" for d in log.get("download_button")
    )


def _html_letters(monkeypatch):
    mts.store_letter_template(
        "en",
        b"<html><body><p>{{ ref }}</p><h2>{{ subject }}</h2><div>{{ body }}</div>"
        b"</body></html>",
        "html",
    )
    monkeypatch.setattr(documents, "html_pdf_available", lambda: True)
    monkeypatch.setattr(
        documents,
        "html_to_pdf",
        lambda html, pdf: (Path(pdf).write_bytes(b"%PDF"), Path(pdf))[1],
    )


def _create_pdf(at, editor_returns, monkeypatch):
    """Press 'Create PDF' while the (browser-only) editor reports `editor_returns`."""
    from secretary.ui import editor

    monkeypatch.setattr(
        editor, "letter_editor", lambda html, **kw: editor_returns(html)
    )
    next(r for r in at.radio if r.label == "What do you want to do?").set_value(
        "Only create the PDF"
    )
    at.run()
    _choose(at, 1, 1)
    next(b for b in at.button if b.label == "Create PDF").click().run()
    assert not at.exception and not at.error


def test_text_edited_on_the_page_is_what_the_letter_contains(plain_data, monkeypatch):
    _html_letters(monkeypatch)
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _create_pdf(
        at,
        lambda html: (
            "<p>Dear <b>Sam</b>,</p><p><br></p>"
            "<p style='font-size:16px'>New line</p><script>x()</script>"
        ),
        monkeypatch,
    )
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert doc.body == "Dear Sam,\n\nNew line"  # plain text for the Send log
        assert "<strong>Sam</strong>" in doc.body_html and "script" not in doc.body_html
        letter = (archive.absolute(doc.docx_file)).read_text(encoding="utf-8")
        assert "<strong>Sam</strong>" in letter and "font-size:12pt" in letter
        assert "Dear Sam Carter" not in letter  # the typed text replaced the default
    engine.dispose()
    assert any(d.label == WORD for d in at.get("download_button"))


def test_untouched_letter_text_stays_plain(plain_data, monkeypatch):
    _html_letters(monkeypatch)
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _create_pdf(at, lambda html: html, monkeypatch)  # the box hands back the same text
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert doc.body_html is None and doc.body == "Dear Sam Carter"
    engine.dispose()


def test_clearing_the_letter_text_is_refused(plain_data, monkeypatch):
    from secretary.ui import editor

    monkeypatch.setattr(editor, "letter_editor", lambda html, **kw: "<p><br></p>")
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at, 1, 1)
    assert any("letter text is empty" in i.value for i in at.info)
    assert not [b for b in at.button if b.label in ("Send email", "Create PDF")]


def test_timeline_shows_the_authority_and_contacts_and_old_rows_still_open(app_data):
    handler, _ = app_data
    _send_once(handler)
    engine = make_engine()
    with session_scope(engine) as s:  # a row from before authorities existed
        new = s.scalars(select(Document)).one()
        s.add(
            Document(
                ref="OLD/1",
                message_type_id=new.message_type_id,
                project_id=new.project_id,
                language="en",
                doc_date=new.doc_date,
                to_addresses=["old@x.com"],
                subject="Old letter",
            )
        )
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "timeline.py"), default_timeout=30).run()
    assert not at.exception
    rows = {r["Ref"]: r for _, r in at.dataframe[0].value.iterrows()}
    assert (rows["SRM/R18/001"]["Authority"], rows["SRM/R18/001"]["Contacts"]) == (
        "SEWA",
        "Plan Drawer – Sam Carter",
    )
    assert (rows["OLD/1"]["Authority"], rows["OLD/1"]["Contacts"]) == ("", "")
    assert rows["OLD/1"]["To"] == "old@x.com"
    # the old row is the newest (same date, higher id), so it is the one open
    assert not any("**Authority:**" in m.value for m in at.markdown)
    assert any("old@x.com" in m.value for m in at.markdown)
