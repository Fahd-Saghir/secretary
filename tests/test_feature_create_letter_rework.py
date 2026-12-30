"""Acceptance tests for docs/features/create-letter-rework (no Word needed)."""

from pathlib import Path

import pytest
import streamlit as st
from conftest import install_letters
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import Document
from secretary.services import directory, documents, sending
from secretary.services import message_types as mts

PAGES = Path(secretary.ui.__file__).parent / "pages"


def _seed(tmp_path, monkeypatch, with_type=True):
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
        directory.create_project(s, "برج النور", "R18", details={})
        directory.create_recipient(s, "هيئة الكهرباء", "ص.ب 1")
        if with_type:
            mt = mts.create_message_type(s, "NOC", "en", tracked_as_invoice=False)
            mts.update_template_texts(
                s,
                mt.templates[0],
                "NOC {{ project.name }}",
                "Dear {{ recipient.name }}",
            )
    engine.dispose()


@pytest.fixture
def page(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    yield AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    st.cache_resource.clear()


def _click(at, label):
    next(b for b in at.button if b.label == label).click().run()


def _docs():
    engine = make_engine()
    with session_scope(engine) as s:
        rows = [(d.ref, d.status) for d in s.scalars(select(Document))]
    engine.dispose()
    return rows


def test_r1_email_choices_click_does_nothing_and_no_email_fields(page):
    """The two email choices, when clicked, do nothing; no email field or send button."""
    assert not sending.EMAIL_CHOICES_ENABLED
    for label in ("Send an email", "Send an email with an official letter"):
        assert next(b for b in page.button if b.label == label).disabled
    assert not [
        b
        for b in page.button
        if "send" in b.label.lower()
        and b.label not in ("Send an email", "Send an email with an official letter")
    ]
    assert not [t for t in page.text_input if "mail" in t.label.lower()]


def test_r4_preview_shows_pdf_and_uses_no_reference_number(page):
    """Preview shows the PDF; no reference number used, nothing archived."""
    _click(page, "Preview PDF")
    assert not page.exception and not page.error
    assert page.get("pdf") or page.session_state["preview"][1] == b"%PDF"
    assert _docs() == []
    _click(page, "Download softcopy")
    assert _docs() == [("SRM/R18/001", "generated")]


def test_r4_create_with_arabic_names_offers_pdf_and_word(page):
    """Download softcopy creates the letter and offers PDF and Word (Arabic data)."""
    _click(page, "Download softcopy")
    assert not page.exception and not page.error
    assert len(_docs()) == 1
    assert len(page.get("download_button")) == 2


def test_r4_duplicate_needs_confirmation(page):
    """The same letter twice asks for 'Create it again anyway'."""
    _click(page, "Download softcopy")
    _click(page, "Download softcopy")
    assert len(_docs()) == 1
    assert any(c.label == "Create it again anyway" for c in page.checkbox)


def test_r5_no_recipient_chosen_still_creates(page):
    """Recipient stays optional."""
    assert page.selectbox(key="send_recipient").value is None
    _click(page, "Download softcopy")
    assert not page.exception and not page.error
    assert _docs() == [("SRM/R18/001", "generated")]


def test_r5_no_subject_set_up_offers_no_actions(tmp_path, monkeypatch):
    """No subject set up: message shown, actions not offered."""
    _seed(tmp_path, monkeypatch, with_type=False)
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    assert at.info or at.warning
    assert not [b for b in at.button if b.label in ("Preview PDF", "Download softcopy")]
    st.cache_resource.clear()
