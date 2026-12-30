"""The Create a letter screen end to end, with no real Word."""

import datetime as dt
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
from secretary.services import archive, directory, documents, sending
from secretary.services import message_types as mts

PAGES = Path(secretary.ui.__file__).parent / "pages"


def _build(tmp_path, monkeypatch, invoice):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))
    st.cache_resource.clear()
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
        directory.create_project(s, "Tower", "R18", details={"client_name": "Acme"})
        directory.create_recipient(s, "SEWA", "PO Box 1")
        mt = mts.create_message_type(s, "NOC", "en", tracked_as_invoice=invoice)
        mts.update_template_texts(
            s, mt.templates[0], "NOC {{ project.name }}", "Dear {{ recipient.name }}"
        )
    engine.dispose()


@pytest.fixture
def app_data(tmp_path, monkeypatch):
    _build(tmp_path, monkeypatch, invoice=True)
    yield tmp_path
    st.cache_resource.clear()


@pytest.fixture
def plain_data(tmp_path, monkeypatch):
    _build(tmp_path, monkeypatch, invoice=False)
    yield tmp_path
    st.cache_resource.clear()


def _download_softcopy(at):
    next(b for b in at.button if b.label == "Download softcopy").click().run()


def _choose(at, recipient=1):
    """Pick the recipient, as a user would."""
    at.selectbox(key="send_recipient").select(recipient).run()
    assert not at.exception


def _editor_args(at) -> dict:
    """What the page gave the letter editor (the box itself runs in a browser)."""
    return json.loads(at.get("component_instance")[0].proto.json_args)


def _create_once():
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception

    _choose(at)
    assert any("Enter the invoice amount" in i.value for i in at.info)

    at.text_input(key="amount0_1").input("1,500")
    at.run()
    assert not at.exception
    assert "Dear SEWA" in _editor_args(at)["html"]
    assert (
        next(t for t in at.text_input if t.label == "Subject line").value == "NOC Tower"
    )

    _download_softcopy(at)
    assert not at.exception and not at.error
    assert any("Reference SRM/R18/001" in s.value for s in at.success)


def test_create_screen_end_to_end(app_data):
    _create_once()
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert s.scalar(select(func.count()).select_from(Document)) == 1
        assert doc.params["amount"] == "1500"
        assert (doc.status, doc.to_addresses, doc.recipient.name) == (
            "generated",
            [],
            "SEWA",
        )
    engine.dispose()


def test_the_page_offers_only_to_create_the_pdf(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    assert "What do you want to do?" not in [r.label for r in at.radio]
    assert not at.multiselect
    assert not [t for t in at.text_input if t.label.startswith("CC")]
    buttons = [b.label for b in at.button]
    assert "Download softcopy" in buttons and "Preview PDF" in buttons
    assert not {"Send email", "Yes, send now"} & set(buttons)
    assert [s.label for s in at.selectbox if s.key == "send_recipient"] == ["Recipient"]
    assert any(
        "confirmed when you press Download softcopy" in c.value for c in at.caption
    )


def test_invoice_type_shows_amount_and_due_date_inputs(app_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    assert at.text_input(key="amount0_1").label == "Amount"
    assert any(d.label.startswith("Due date") for d in at.date_input)


def test_bad_invoice_amount_is_explained_nothing_is_created(app_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at)
    at.text_input(key="amount0_1").input("-3")
    at.run()
    assert not at.exception
    assert any("more than zero" in i.value for i in at.info)
    assert not [
        b for b in at.button if b.label == "Download softcopy"
    ]  # page stops before it


def test_plain_type_has_no_amount_input(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at)
    assert not [t for t in at.text_input if t.label == "Amount"]
    assert len(at.date_input) == 1  # only the letter date
    _download_softcopy(at)
    assert not at.exception and not at.error
    assert any("Reference SRM/R18/001" in s.value for s in at.success)


def test_create_pdf_archives_it_and_offers_the_download(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    _download_softcopy(at)
    assert not at.exception and not at.error
    assert any("PDF created and archived" in s.value for s in at.success)
    assert any(d.label == "Download the PDF" for d in at.get("download_button"))
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert (doc.status, doc.ref, doc.to_addresses) == (
            "generated",
            "SRM/R18/001",
            [],
        )
        assert doc.recipient_id is None  # the recipient is optional
    engine.dispose()


def test_a_second_identical_click_is_stopped_and_can_be_confirmed(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _download_softcopy(at)
    _download_softcopy(at)
    assert any("identical message" in e.value for e in at.error)
    next(c for c in at.checkbox if c.label == "Create it again anyway").check().run()
    _download_softcopy(at)
    assert not at.exception
    engine = make_engine()
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(Document)) == 1 + 1
    engine.dispose()


def test_not_ready_type_is_explained(app_data):
    mts.letter_path("en").unlink()
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    assert any("not ready" in w.value for w in at.warning)


def _add_old_sent_letter():
    """A letter emailed by an older version: it has addresses, and no recipient."""
    engine = make_engine()
    with session_scope(engine) as s:
        mt = mts.list_message_types(s)[0]
        project = directory.list_projects(s)[0]
        s.add(
            Document(
                ref="OLD/1",
                message_type_id=mt.id,
                project_id=project.id,
                language="en",
                doc_date=dt.date(2030, 1, 1),  # the newest, so it is the open one
                to_addresses=["old@x.com", "older@x.com"],
                subject="Old letter",
                status="sent",
            )
        )
    engine.dispose()


def test_send_log_shows_a_created_letter_with_its_recipient(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at)
    _download_softcopy(at)
    log = AppTest.from_file(str(PAGES / "send_log.py"), default_timeout=30).run()
    assert not log.exception
    row = log.dataframe[0].value.iloc[0]
    assert row["Ref"] == "SRM/R18/001"
    assert (row["Recipient"], row["To"]) == ("SEWA", "")
    assert "Contacts" not in log.dataframe[0].value.columns
    shown = " ".join(m.value for m in log.markdown)
    assert "**Recipient:** SEWA" in shown and "Contacts" not in shown


def test_send_log_still_shows_the_addresses_of_an_old_emailed_letter(plain_data):
    _add_old_sent_letter()
    log = AppTest.from_file(str(PAGES / "send_log.py"), default_timeout=30).run()
    assert not log.exception
    row = log.dataframe[0].value.iloc[0]
    assert (row["Recipient"], row["To"]) == ("", "old@x.com, older@x.com")
    assert row["Status"] == "Sent"
    assert any("old@x.com, older@x.com" in m.value for m in log.markdown)


def test_invoice_dashboard_and_marking_paid(app_data):
    _create_once()
    at = AppTest.from_file(str(PAGES / "invoices.py"), default_timeout=30).run()
    assert not at.exception
    assert at.dataframe[0].value.iloc[0]["Amount"] == "1,500.00"
    assert at.metric[0].value == "1,500.00"  # outstanding

    next(b for b in at.button if b.label == "Mark as paid").click().run()
    assert not at.exception and not at.error
    assert any("marked as paid" in s.value for s in at.success)
    assert at.metric[0].value == "0.00"


def test_any_recipient_can_be_written_to_about_any_project(plain_data):
    """The project does not limit which recipient can be written to."""
    engine = make_engine()
    with session_scope(engine) as s:
        directory.create_recipient(s, "DEWA", "PO Box 2")
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    assert at.title[0].value == "Create a letter"
    assert at.selectbox(key="send_recipient").value is None
    _choose(at, 2)
    _download_softcopy(at)
    assert not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert doc.client_name == "Acme"  # the project's Client at the time
        assert doc.recipient.name == "DEWA"
    engine.dispose()
    # the page no longer offers a client
    at2 = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not [b for b in at2.selectbox if "Client" in b.label]


WORD = "Download the Word file to edit"


def test_created_pdf_comes_with_a_word_file(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _download_softcopy(at)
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
    _choose(at)
    _download_softcopy(at)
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
    """Press 'Download softcopy' while the (browser-only) editor reports `editor_returns`."""
    from secretary.ui import editor

    monkeypatch.setattr(
        editor, "letter_editor", lambda html, **kw: editor_returns(html)
    )
    _choose(at)
    _download_softcopy(at)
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
        assert "Dear SEWA" not in letter  # the typed text replaced the default
    engine.dispose()
    assert any(d.label == WORD for d in at.get("download_button"))


def test_untouched_letter_text_stays_plain(plain_data, monkeypatch):
    _html_letters(monkeypatch)
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _create_pdf(at, lambda html: html, monkeypatch)  # the box hands back the same text
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert doc.body_html is None and doc.body == "Dear SEWA"
    engine.dispose()


def test_clearing_the_letter_text_is_refused(plain_data, monkeypatch):
    from secretary.ui import editor

    monkeypatch.setattr(editor, "letter_editor", lambda html, **kw: "<p><br></p>")
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at)
    assert any("letter text is empty" in i.value for i in at.info)
    assert not [b for b in at.button if b.label == "Download softcopy"]


def test_timeline_shows_the_recipient_and_old_rows_still_open(plain_data):
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    _choose(at)
    _download_softcopy(at)
    _add_old_sent_letter()
    at = AppTest.from_file(str(PAGES / "timeline.py"), default_timeout=30).run()
    assert not at.exception
    columns = at.dataframe[0].value.columns
    assert "Recipient" in columns and "Contacts" not in columns
    rows = {r["Ref"]: r for _, r in at.dataframe[0].value.iterrows()}
    assert rows["SRM/R18/001"]["Recipient"] == "SEWA"
    assert rows["OLD/1"]["Recipient"] == ""
    assert rows["OLD/1"]["To"] == "old@x.com, older@x.com"
    assert any("old@x.com" in m.value for m in at.markdown)


def _choice_buttons(at):
    return [b for b in at.button if b.key and b.key.startswith("choice_")]


def _plain_page():
    return AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()


def test_email_choices_are_off_by_default():
    assert sending.EMAIL_CHOICES_ENABLED is False


def test_three_choices_the_first_selected_the_email_ones_disabled(plain_data):
    at = _plain_page()
    assert not at.exception
    choices = _choice_buttons(at)
    assert [b.label for b in choices] == [
        "Create an official letter",
        "Send an email",
        "Send an email with an official letter",
    ]
    assert [b.disabled for b in choices] == [False, True, True]
    assert choices[0].proto.type == "primary"
    assert any("switched off" in c.value for c in at.caption)
    assert not [t for t in at.text_input if "mail" in t.label.lower()]


def test_a_remembered_email_choice_is_ignored_while_switched_off(
    plain_data, monkeypatch
):
    sent = []
    monkeypatch.setattr(
        "smtplib.SMTP.send_message", lambda *a, **k: sent.append(a), raising=False
    )
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30)
    at.session_state["send_choice"] = "email"
    at.run()
    assert not at.exception and at.date_input
    _download_softcopy(at)
    assert not at.exception and not at.error
    assert not sent


def test_with_the_switch_on_an_email_choice_shows_a_note_and_no_actions(
    plain_data, monkeypatch
):
    monkeypatch.setattr(sending, "EMAIL_CHOICES_ENABLED", True)
    at = _plain_page()
    assert [b.disabled for b in _choice_buttons(at)] == [False, False, False]
    _choice_buttons(at)[1].click().run()
    assert not at.exception
    assert any("not available yet" in i.value for i in at.info)
    buttons = [b.label for b in at.button]
    assert "Download softcopy" not in buttons and "Preview PDF" not in buttons


def test_official_is_the_default_and_the_choice_is_stored(plain_data):
    at = _plain_page()
    assert at.radio(key="send_official").value == "Official (with stamp)"
    _download_softcopy(at)
    at.radio(key="send_official").set_value("Unofficial (no stamp)")
    at.session_state["nonce"] += 1  # a new letter, not a duplicate
    at.run()
    _download_softcopy(at)
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        rows = s.scalars(select(Document).order_by(Document.id)).all()
        assert [d.official for d in rows] == [True, False]
    engine.dispose()


@pytest.mark.parametrize("drop", ["recipient", "project", "both"])
def test_nothing_to_pick_points_to_the_directory_page(plain_data, drop):
    engine = make_engine()
    with session_scope(engine) as s:
        if drop in ("recipient", "both"):
            directory.set_archived(s, directory.list_recipients(s)[0], True)
        if drop in ("project", "both"):
            directory.set_archived(s, directory.list_projects(s)[0], True)
    engine.dispose()
    at = _plain_page()
    assert not at.exception
    messages = [i.value for i in at.info]
    assert len(messages) == (2 if drop == "both" else 1)
    assert all("Projects and recipients" in m for m in messages)
    assert not at.date_input
    assert not [b for b in at.button if b.label in ("Preview PDF", "Download softcopy")]


def test_no_quick_add_and_a_new_recipient_shows_on_the_next_run(plain_data):
    at = _plain_page()
    labels = [b.label for b in at.button]
    assert "Add recipient" not in labels and "Add project" not in labels
    assert not at.expander
    engine = make_engine()
    with session_scope(engine) as s:
        directory.create_recipient(s, "DEWA", "")
    engine.dispose()
    at.run()
    assert len(at.selectbox(key="send_recipient").options) == 2


def _engine_counts():
    engine = make_engine()
    with session_scope(engine) as s:
        count = s.scalar(select(func.count()).select_from(Document))
    engine.dispose()
    return count


def test_preview_writes_nothing_and_offers_no_download(plain_data):
    at = _plain_page()
    next(b for b in at.button if b.label == "Preview PDF").click().run()
    assert not at.exception and not at.error
    assert at.session_state["preview"][1] == b"%PDF"
    assert _engine_counts() == 0
    assert not list((plain_data / "archive").rglob("*.pdf"))
    assert not at.get("download_button")


def test_a_changed_letter_hides_the_preview_and_creating_clears_it(plain_data):
    at = _plain_page()
    next(b for b in at.button if b.label == "Preview PDF").click().run()
    at.session_state["send_official"] = "Unofficial (no stamp)"
    at.run()
    assert any("changed since the last preview" in c.value for c in at.caption)
    _download_softcopy(at)
    assert "preview" not in at.session_state


def test_download_softcopy_offers_the_pdf_and_the_word_file(plain_data):
    at = _plain_page()
    _download_softcopy(at)
    assert not at.exception and not at.error
    assert _engine_counts() == 1
    labels = [d.label for d in at.get("download_button")]
    assert labels == ["Download the PDF", WORD]


def test_no_word_file_means_only_the_pdf_button(plain_data, monkeypatch):
    from secretary.ui import common

    monkeypatch.setattr(common, "word_bytes", lambda path: None)
    at = _plain_page()
    _download_softcopy(at)
    assert not at.exception and not at.error
    assert [d.label for d in at.get("download_button")] == ["Download the PDF"]


def test_html_letter_without_word_still_offers_the_word_copy(plain_data, monkeypatch):
    _html_letters(monkeypatch)
    monkeypatch.setattr(documents, "word_available", lambda: False)
    at = _plain_page()
    _download_softcopy(at)
    assert not at.exception and not at.error
    assert WORD in [d.label for d in at.get("download_button")]


def _failing_conversion(monkeypatch):
    def fail(docx, pdf, timeout=0):
        raise documents.RenderError("Word crashed")

    monkeypatch.setattr(documents, "convert_to_pdf", fail)


def test_a_failed_preview_shows_the_error_and_writes_nothing(plain_data, monkeypatch):
    _failing_conversion(monkeypatch)
    at = _plain_page()
    next(b for b in at.button if b.label == "Preview PDF").click().run()
    assert not at.exception
    assert any("could not be created" in e.value for e in at.error)
    assert _engine_counts() == 0


def test_a_failed_softcopy_leaves_a_failed_row_and_no_download(plain_data, monkeypatch):
    _failing_conversion(monkeypatch)
    at = _plain_page()
    _download_softcopy(at)
    assert not at.exception
    assert not at.get("download_button")
    engine = make_engine()
    with session_scope(engine) as s:
        doc = s.scalars(select(Document)).one()
        assert (doc.status, doc.ref) == ("failed", "SRM/R18/001")
    engine.dispose()
