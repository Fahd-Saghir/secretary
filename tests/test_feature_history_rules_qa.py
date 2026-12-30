"""QA acceptance tests for docs/features/history-rules (independent of the developer's
tests). No Microsoft Word needed: a fake converter stands in for it."""

import datetime as dt
from pathlib import Path

import pytest
import streamlit as st
from conftest import install_letters
from sqlalchemy import func, select
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import Document, DocumentFile, Invoice
from secretary.services import (
    archive,
    directory,
    documents,
    refs,
    sending,
    smtp,
    uploads,
)
from secretary.services import message_types as mts
from secretary.services.settings import SmtpSettings, save_smtp

PAGES = Path(secretary.ui.__file__).parent / "pages"
PDF = b"%PDF-1.4\n1 0 obj\n"


def _fake_pdf(docx_path, pdf_path, timeout=0):
    Path(pdf_path).write_bytes(b"%PDF-1.4 fake")
    return Path(pdf_path)


@pytest.fixture(autouse=True)
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    monkeypatch.setattr(documents, "word_available", lambda: True)
    monkeypatch.setattr(documents, "convert_to_pdf", _fake_pdf)
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


def _count(session, model):
    return session.scalar(select(func.count()).select_from(model))


@pytest.fixture
def draft(session):
    project = directory.create_project(session, "Qa Tower", "Q1")
    recipient = directory.create_recipient(session, "Fake Authority", "PO Box 9")
    mt = mts.create_message_type(session, "NOC", "en", tracked_as_invoice=True)
    install_letters("en")
    mts.update_template_texts(
        session, mt.templates[0], "NOC", "Dear {{ recipient.name }}"
    )
    session.commit()
    return sending.Draft(
        project=project,
        message_type=mt,
        language="en",
        recipient=recipient,
        date=dt.date(2026, 12, 4),
        send_email=False,
        params={"amount": "10", "due_date": dt.date(2027, 1, 15)},
    )


def test_r2_a_sent_email_is_written_as_sent_with_one_row(session, draft, smtp_server):
    """Given an email is sent, then its entry is written as today."""
    handler, port = smtp_server
    save_smtp(
        session,
        SmtpSettings(
            host="127.0.0.1",
            port=port,
            security="none",
            sender_name="Dad",
            sender_address="me@test.com",
            bcc_address="",
        ),
    )
    draft.send_email, draft.to = True, ["sam@x.com"]
    doc = sending.send(session, draft)
    assert doc.status == "sent" and doc.sent_at is not None
    assert len(handler.envelopes) == 1
    assert _count(session, Document) == 1
    assert _count(session, Invoice) == 1


def test_r2_one_created_letter_is_exactly_one_entry_and_next_number_moves(
    session, draft
):
    """Given a letter is created, then exactly one entry appears."""
    doc = sending.send(session, draft)
    assert (doc.status, _count(session, Document), _count(session, Invoice)) == (
        "generated",
        1,
        1,
    )
    assert refs.suggest_ref(session, draft.project).endswith("002")


def test_r3_several_uploads_same_and_arabic_names_all_kept_newest_first(session, draft):
    """Same names get distinct files; Arabic names shown as typed; newest first."""
    doc = sending.send(session, draft)
    names = ["scan.pdf", "scan.pdf", "مرفق مهم.pdf"]
    stored = [uploads.add_upload(session, doc, n, PDF) for n in names]
    assert len({u.file for u in stored}) == 3
    listed = uploads.list_uploads(session, doc)
    assert [u.original_name for u in listed] == names[::-1]
    assert all(archive.absolute(u.file).exists() for u in stored)


def test_r3_oversize_and_wrong_type_refused_nothing_stored(session, draft):
    """Refused uploads store nothing."""
    doc = sending.send(session, draft)
    before = sorted(p for p in archive.archive_root().rglob("*") if p.is_file())
    for name, content in [
        ("a.txt", b"x"),
        ("b.pdf", PDF + b"0" * uploads.MAX_BYTES),
        ("c.pdf", b""),
    ]:
        with pytest.raises(ValueError):
            uploads.add_upload(session, doc, name, content)
    assert _count(session, DocumentFile) == 0
    assert sorted(p for p in archive.archive_root().rglob("*") if p.is_file()) == before


def test_r3_upload_works_on_an_archived_project_letter(session, draft):
    """Archived records: a letter of an archived project still accepts uploads."""
    doc = sending.send(session, draft)
    draft.project.archived = True
    session.commit()
    assert uploads.add_upload(session, doc, "scan.pdf", PDF).id


def _page(name):
    at = AppTest.from_file(str(PAGES / name), default_timeout=30).run()
    assert not at.exception
    return at


def _db_counts():
    engine = make_engine()
    with session_scope(engine) as s:
        out = (_count(s, Document), _count(s, Invoice))
    engine.dispose()
    return out


@pytest.fixture
def empty_app():
    install_letters("en")
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        directory.create_project(s, "Qa Tower", "Q1")
        directory.create_recipient(s, "Fake Authority", "PO Box 9")
        mt = mts.create_message_type(s, "NOC", "en", tracked_as_invoice=True)
        mts.update_template_texts(
            s, mt.templates[0], "NOC", "Dear {{ recipient.name }}"
        )
    engine.dispose()


def _fill(at):
    at.selectbox(key="send_recipient").select(1).run()
    at.text_input(key="amount0_1").input("1,500").run()


def test_r2_preview_pdf_button_writes_nothing(empty_app):
    """Given Preview PDF is pressed, no letter, file or number is used."""
    at = _page("send.py")
    _fill(at)
    next(b for b in at.button if b.label == "Preview PDF").click().run()
    assert not at.exception
    assert _db_counts() == (0, 0)
    engine = make_engine()
    with session_scope(engine) as s:
        project = (
            directory.list_projects(s)[0]
            if hasattr(directory, "list_projects")
            else None
        )
        if project is not None:
            assert refs.suggest_ref(s, project).endswith("001")
    engine.dispose()
    root = archive.archive_root()
    assert not root.exists() or not [p for p in root.rglob("*") if p.is_file()]


def test_r2_download_softcopy_creates_exactly_one_row_in_each_history_page(empty_app):
    """Given Download softcopy succeeds, one entry in Send log, Timeline, Invoices."""
    at = _page("send.py")
    _fill(at)
    next(b for b in at.button if b.label == "Download softcopy").click().run()
    assert not at.exception
    assert _db_counts() == (1, 1)
    assert len(_page("send_log.py").dataframe[0].value) == 1
    assert len(_page("timeline.py").dataframe[0].value) == 1
    assert len(_page("invoices.py").dataframe[0].value) == 1


def test_r3_ui_two_uploads_listed_newest_first(empty_app):
    """Given several uploads in the page, then they are listed newest first."""
    at = _page("send.py")
    _fill(at)
    next(b for b in at.button if b.label == "Download softcopy").click().run()
    at = _page("send_log.py")
    for name in ("first.pdf", "second.pdf"):
        at.get("file_uploader")[0].upload(name, PDF, "application/pdf")
        next(b for b in at.button if b.label == "Upload").click().run()
        assert not at.exception
    texts = [t.value for t in at.get("text") if t.value.endswith(")")]
    shown = [t for t in texts if t.startswith(("first.pdf", "second.pdf"))]
    assert [t.split(" ")[0] for t in shown] == ["second.pdf", "first.pdf"]
