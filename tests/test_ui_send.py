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
        directory.create_contact(s, client, "Sam Carter", "sam@x.com")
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

    at.multiselect[0].select(1)  # To: Sam (contact id 1)
    at.run()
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
    at.multiselect[0].select(1)
    at.run()
    at.text_input(key="amount0_1").input("-3")
    at.run()
    assert not at.exception
    assert any("more than zero" in i.value for i in at.info)
    assert not [b for b in at.button if b.label == "Send email"]  # page stops before it
    assert handler.envelopes == []


def test_plain_type_has_no_amount_input(plain_data):
    handler, _ = plain_data
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    at.multiselect[0].select(1)
    at.run()
    assert not at.exception
    assert not [t for t in at.text_input if t.label == "Amount"]
    assert len(at.date_input) == 1  # only the letter date
    _confirm_and_send(at, handler)
    assert not at.exception and not at.error
    assert any("Reference SRM/R18/001" in s.value for s in at.success)
    assert len(handler.envelopes) == 1


def test_cancelling_the_confirmation_sends_nothing(plain_data):
    handler, _ = plain_data
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    at.multiselect[0].select(1)
    at.run()
    next(b for b in at.button if b.label == "Send email").click().run()
    shown = " ".join(m.value for m in at.markdown)
    assert "Sam Carter" in shown and "SRM/R18/001" in shown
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
    assert at.dataframe[0].value.iloc[0]["Ref"] == "SRM/R18/001"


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


def test_any_contact_can_be_written_to_about_any_project(plain_data):
    """The client is only filed with the letter; it never limits the choices."""
    handler, _ = plain_data
    engine = make_engine()
    with session_scope(engine) as s:
        other = directory.create_client(s, "Other Co")
        directory.create_contact(s, other, "Lina Hart", "lina@y.com")  # id 2
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    # contacts are listed without a client having been chosen, linked or not
    assert len(at.multiselect[0].options) == 2
    assert at.title[0].value == "Create a letter"
    at.multiselect[0].select(2)  # Lina belongs to Other Co, the project to Acme
    at.run()
    assert not at.exception
    _confirm_and_send(at, handler)
    assert not at.exception and not at.error
    assert len(handler.envelopes) == 1
    assert "lina@y.com" in handler.envelopes[0].rcpt_tos
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert doc.client.name == "Acme"  # the project's only client is the default
    engine.dispose()
    # and it can be changed or left out
    at2 = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    box = next(b for b in at2.selectbox if b.label == "Client (optional)")
    assert box.value == 1 and "Other Co" in box.options


WORD = "Download the Word file to edit"


def test_preview_offers_the_word_file_for_editing(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    at.multiselect[0].select(1)
    at.run()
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
    at.multiselect[0].select(1)
    at.run()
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
    at.multiselect[0].select(1)
    at.run()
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
    at.multiselect[0].select(1)
    at.run()
    assert not at.exception
    assert any("letter text is empty" in i.value for i in at.info)
    assert not [b for b in at.button if b.label in ("Send email", "Create PDF")]
