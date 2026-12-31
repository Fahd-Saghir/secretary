"""Tests for "History is written only by upload, email sent, letter created"
(docs/features/history-rules).

None of these needs Microsoft Word: Word letters use a fake converter and HTML
letters a fake PDF engine.
"""

import datetime as dt
import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest
import streamlit as st
from alembic import command
from conftest import install_letters
from docx import Document as WordDocument
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import sessionmaker
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import (
    Document,
    DocumentFile,
    Invoice,
    MessageType,
    Project,
    Recipient,
)
from secretary.db.session import alembic_config, data_dir
from secretary.services import (
    archive,
    backup,
    directory,
    documents,
    invoices,
    letter_style,
    refs,
    sending,
    smtp,
    timeline,
    transfer,
    uploads,
)
from secretary.services import message_types as mts
from secretary.services.settings import SmtpSettings, save_smtp
from secretary.ui import common

PAGES = Path(secretary.ui.__file__).parent / "pages"
TODAY = dt.date(2026, 12, 4)
FIRST = "SRM/R18/001"
FIRST_FILES = [
    "Marina Tower/2026/SRM_R18_001.docx",
    "Marina Tower/2026/SRM_R18_001.pdf",
]


def _fake_pdf(docx_path, pdf_path, timeout=0):
    Path(pdf_path).write_bytes(b"%PDF-1.4 fake")
    return Path(pdf_path)


def _raiser(error):
    def raise_it(*_args, **_kwargs):
        raise error

    return raise_it


@pytest.fixture(autouse=True)
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    monkeypatch.setattr(documents, "word_available", lambda: True)
    monkeypatch.setattr(documents, "convert_to_pdf", _fake_pdf)
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


@pytest.fixture
def draft(session):
    """A PDF-only letter draft for project R18 and recipient SEWA."""
    project = directory.create_project(
        session, "Marina Tower", "R18", details={"client_name": "Acme"}
    )
    recipient = directory.create_recipient(session, "SEWA", "PO Box 1\nSharjah")
    mt = mts.create_message_type(session, "NOC", "en")
    install_letters("en")
    mts.update_template_texts(
        session,
        mt.templates[0],
        "NOC - {{ project.name }}",
        "Dear {{ recipient.name }}, ref {{ ref }}",
    )
    session.commit()
    return sending.Draft(
        project=project,
        message_type=mt,
        language="en",
        recipient=recipient,
        date=TODAY,
        send_email=False,
    )


def _archive_files() -> list[Path]:
    root = archive.archive_root()
    return sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []


def _count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def _marker() -> Path:
    return data_dir() / "creating.json"


def _nothing_written(session, draft) -> None:
    assert _count(session, Document) == 0
    assert _count(session, Invoice) == 0
    assert _archive_files() == []
    assert not _marker().exists()
    assert refs.suggest_ref(session, draft.project) == FIRST


def _invoice_type(session, draft) -> None:
    mts.update_message_type(
        session, draft.message_type, draft.message_type.name, "", True
    )
    draft.params = {"amount": "10", "due_date": dt.date(2027, 1, 15)}


def _letter_text(doc) -> str:
    word = WordDocument(str(archive.absolute(doc.docx_file)))
    return "\n".join(p.text for p in word.paragraphs)


def _second_session(engine):
    return sessionmaker(engine, expire_on_commit=False)()


def _same_draft_in(other, draft) -> sending.Draft:
    return sending.Draft(
        project=other.get(Project, draft.project.id),
        message_type=other.get(MessageType, draft.message_type.id),
        language=draft.language,
        date=draft.date,
        recipient=other.get(Recipient, draft.recipient.id),
        send_email=False,
    )


def _while_the_pdf_is_made(monkeypatch, action) -> None:
    """Run `action` once, in the middle of the first letter's PDF step."""
    done = []

    def convert(docx_path, pdf_path, timeout=0):
        if not done:
            done.append(True)
            action()
        return _fake_pdf(docx_path, pdf_path)

    monkeypatch.setattr(documents, "convert_to_pdf", convert)


# ---- R1: a letter that cannot be made writes nothing --------------------------------


def _pdf_error(m, session):
    m.setattr(documents, "convert_to_pdf", _raiser(documents.RenderError("Word died")))


def _disk_full_while_rendering(m, session):
    m.setattr(documents, "convert_to_pdf", _raiser(OSError("disk full")))


def _second_copy_fails(m, session):
    real = shutil.copyfile
    calls = []

    def copy(source, target):
        calls.append(target)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(source, target)

    m.setattr(sending.shutil, "copyfile", copy)


def _commit_fails(m, session):
    m.setattr(session, "commit", _raiser(OSError("database is locked")))


@pytest.mark.parametrize(
    "fault",
    [_pdf_error, _disk_full_while_rendering, _second_copy_fails, _commit_fails],
)
def test_a_letter_that_cannot_be_made_writes_nothing_and_frees_the_number(
    session, draft, monkeypatch, fault
):
    _invoice_type(session, draft)
    with monkeypatch.context() as m:
        fault(m, session)
        with pytest.raises(ValueError):
            sending.send(session, draft)
    _nothing_written(session, draft)

    doc = sending.send(session, draft)  # the same number, no gap
    assert (doc.ref, doc.status) == (FIRST, "generated")
    assert [
        p.relative_to(archive.archive_root()).as_posix() for p in _archive_files()
    ] == [
        FIRST_FILES[0],
        FIRST_FILES[1],
    ]
    assert not _marker().exists()


def test_the_page_message_says_what_went_wrong(session, draft, monkeypatch):
    monkeypatch.setattr(documents, "convert_to_pdf", _raiser(OSError("disk full")))
    with pytest.raises(
        ValueError, match=r"could not be created \(OSError\): disk full"
    ):
        sending.send(session, draft)


def test_an_archive_file_that_is_in_the_way_is_never_touched(session, draft):
    path = archive.absolute(FIRST_FILES[1])
    path.parent.mkdir(parents=True)
    path.write_bytes(b"precious")
    with pytest.raises(documents.RenderError, match=r"SRM_R18_001\.pdf\)"):
        sending.send(session, draft)
    assert path.read_bytes() == b"precious"
    assert _count(session, Document) == 0
    assert not _marker().exists()
    assert refs.suggest_ref(session, draft.project) == FIRST

    path.rename(path.with_name("moved.pdf"))  # the user moves it away
    assert sending.send(session, draft).ref == FIRST


def test_a_crash_while_the_pdf_is_made_leaves_nothing(session, draft, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(documents, "convert_to_pdf", _raiser(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            sending.send(session, draft)
    _nothing_written(session, draft)
    assert sending.send(session, draft).ref == FIRST


def test_a_crash_after_copying_is_cleaned_up_by_the_next_letter(
    session, draft, monkeypatch
):
    real = shutil.copyfile
    calls = []

    def copy(source, target):
        calls.append(target)
        if len(calls) == 2:
            raise KeyboardInterrupt  # the program is stopped between the two copies
        return real(source, target)

    with monkeypatch.context() as m:
        m.setattr(sending.shutil, "copyfile", copy)
        with pytest.raises(KeyboardInterrupt):
            sending.send(session, draft)
    assert _count(session, Document) == 0  # the database rolled back
    assert json.loads(_marker().read_text(encoding="utf-8")) == FIRST_FILES
    assert len(_archive_files()) == 1  # the orphan the marker points at

    doc = sending.send(
        session, draft
    )  # would stop at "already exist" without the clean-up
    assert doc.ref == FIRST
    assert not _marker().exists()
    assert archive.absolute(doc.pdf_file).read_bytes() == b"%PDF-1.4 fake"
    assert archive.absolute(doc.docx_file).exists()


def test_a_marker_that_cannot_be_cleaned_up_survives_and_the_number_stays_free(
    session, draft, monkeypatch
):
    real = shutil.copyfile
    calls = []

    def copy(source, target):
        calls.append(target)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(source, target)

    with monkeypatch.context() as m:
        m.setattr(sending.shutil, "copyfile", copy)
        with pytest.raises(KeyboardInterrupt):
            sending.send(session, draft)
    real_unlink = Path.unlink

    def locked(self, missing_ok=False):
        if self.suffix == ".docx":
            raise PermissionError("in use")
        return real_unlink(self, missing_ok=missing_ok)

    with monkeypatch.context() as m:
        m.setattr(Path, "unlink", locked)
        with pytest.raises(ValueError, match="PermissionError"):
            sending.send(session, draft)
    assert json.loads(_marker().read_text(encoding="utf-8")) == FIRST_FILES
    assert _count(session, Document) == 0
    assert sending.send(session, draft).ref == FIRST  # the next letter cleans up
    assert not _marker().exists()


def test_a_project_deleted_in_the_meantime_gives_a_clear_message(session, draft):
    draft.recipient = Recipient(id=999, name="Ghost", address="")
    with pytest.raises(ValueError, match="deleted in the meantime"):
        sending.send(session, draft)
    _nothing_written(session, draft)


def test_a_marker_left_after_a_commit_keeps_the_letters_files(session, draft):
    first = sending.send(session, draft)
    _marker().write_text(json.dumps([first.docx_file, first.pdf_file]), "utf-8")
    second = sending.send(session, draft, allow_duplicate=True)
    assert second.ref == "SRM/R18/002"
    assert archive.absolute(first.docx_file).exists()
    assert archive.absolute(first.pdf_file).exists()
    assert not _marker().exists()


@pytest.mark.parametrize(
    "content", [b"{not json", b"\xff\xfe\x00", b'{"a": 1}', b"[1, null]"]
)
def test_an_unreadable_marker_is_no_error(session, draft, content):
    _marker().write_bytes(content)
    assert sending.send(session, draft).ref == FIRST
    assert not _marker().exists()


def test_files_not_in_the_marker_are_never_removed(session, draft):
    stranger = archive.absolute("Marina Tower/2026/other.pdf")
    stranger.parent.mkdir(parents=True)
    stranger.write_bytes(b"mine")
    _marker().write_text(json.dumps(FIRST_FILES), "utf-8")
    assert sending.send(session, draft).ref == FIRST
    assert stranger.read_bytes() == b"mine"


def test_a_rollback_gives_the_reserved_number_back(session, draft):
    assert refs.reserve_ref(session, draft.project) == FIRST
    session.rollback()
    assert refs.suggest_ref(session, draft.project) == FIRST
    assert refs.reserve_ref(session, draft.project) == FIRST
    session.commit()  # a kept number is not given out again
    assert refs.suggest_ref(session, draft.project) == "SRM/R18/002"


def test_a_number_taken_by_another_tab_while_the_pdf_is_made(
    engine, session, draft, monkeypatch
):
    other = _second_session(engine)
    _while_the_pdf_is_made(
        monkeypatch,
        lambda: sending.send(other, _same_draft_in(other, draft)),
    )
    doc = sending.send(session, draft, allow_duplicate=True)
    assert doc.ref == "SRM/R18/002"
    assert "SRM/R18/002" in _letter_text(doc)  # the printed number is the real one
    assert "SRM/R18/001" not in _letter_text(doc)
    assert _count(session, Document) == 2
    assert len(_archive_files()) == 4
    other.close()


def test_the_same_letter_finished_by_another_tab_is_a_duplicate(
    engine, session, draft, monkeypatch
):
    other = _second_session(engine)
    _while_the_pdf_is_made(
        monkeypatch,
        lambda: sending.send(other, _same_draft_in(other, draft)),
    )
    with pytest.raises(sending.DuplicateSendError, match=FIRST):
        sending.send(session, draft)
    assert _count(session, Document) == 1
    other.close()


def test_the_database_can_be_written_while_the_pdf_is_made(
    engine, session, draft, monkeypatch
):
    other = _second_session(engine)

    def write_elsewhere():
        directory.create_project(other, "Other", "O1")
        other.commit()

    _while_the_pdf_is_made(monkeypatch, write_elsewhere)
    assert sending.send(session, draft).ref == FIRST
    assert session.scalar(select(Project.id).where(Project.name == "Other"))
    other.close()


@pytest.fixture
def html_letters(monkeypatch):
    monkeypatch.setattr(documents, "word_available", lambda: False)
    monkeypatch.setattr(documents, "html_pdf_available", lambda: True)
    monkeypatch.setattr(
        documents,
        "html_to_pdf",
        lambda html, pdf: (Path(pdf).write_bytes(b"%PDF-1.4 fake"), Path(pdf))[1],
    )
    mts.store_letter_template(
        "en", b"<p>{{ ref }}</p><h1>{{ subject }}</h1><div>{{ body }}</div>", "html"
    )


def test_an_html_letter_without_word_is_created(session, draft, html_letters):
    doc = sending.send(session, draft)
    assert doc.docx_file.endswith(".html") and doc.status == "generated"
    assert FIRST in archive.absolute(doc.docx_file).read_text(encoding="utf-8")
    assert archive.absolute(doc.pdf_file).exists()


def test_an_html_letter_whose_pdf_fails_writes_nothing(
    session, draft, html_letters, monkeypatch
):
    monkeypatch.setattr(
        documents, "html_to_pdf", _raiser(documents.RenderError("no engine"))
    )
    with pytest.raises(documents.RenderError, match="no engine"):
        sending.send(session, draft)
    _nothing_written(session, draft)


def test_one_letter_gives_one_row_everywhere(session, draft):
    _invoice_type(session, draft)
    doc = sending.send(session, draft)
    assert [d.id for d in sending.recent_documents(session)] == [doc.id]
    rows = timeline.list_documents(session, None, None, "", None, None, limit=10)
    assert [(d.id, i is not None) for d, i in rows] == [(doc.id, True)]
    assert len(invoices.list_invoices(session, TODAY, state="", limit=None)) == 1


# ---- R1 and R2 on the email path (the switch is off, the code keeps its rule) ----------


@pytest.fixture
def email_draft(session, draft, smtp_server):
    handler, port = smtp_server
    save_smtp(
        session,
        SmtpSettings(
            host="127.0.0.1",
            port=port,
            security="none",
            sender_name="Dad",
            sender_address="me@test.com",
            bcc_address="archive@test.com",
        ),
    )
    draft.send_email, draft.to = True, ["sam@x.com"]
    return handler, draft


def test_an_email_whose_pdf_cannot_be_made_writes_nothing_and_sends_nothing(
    session, email_draft, monkeypatch
):
    handler, draft = email_draft
    monkeypatch.setattr(documents, "convert_to_pdf", _raiser(OSError("disk full")))
    with pytest.raises(ValueError):
        sending.send(session, draft)
    _nothing_written(session, draft)
    assert handler.envelopes == []


def test_a_crash_while_emailing_leaves_a_complete_pending_row(
    session, email_draft, monkeypatch
):
    _, draft = email_draft
    monkeypatch.setattr(smtp, "send_message", _raiser(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        sending.send(session, draft)
    session.rollback()
    doc = session.scalars(select(Document)).one()
    assert (doc.status, doc.ref) == ("pending", FIRST)
    assert doc.subject == "NOC - Marina Tower" and doc.body.startswith("Dear SEWA")
    assert archive.absolute(doc.pdf_file).exists()
    assert archive.absolute(doc.docx_file).exists()


def test_a_failed_email_keeps_its_row_and_its_number(session, email_draft, monkeypatch):
    handler, draft = email_draft
    monkeypatch.setattr(smtp, "get_password", lambda login: "wrong")
    doc = sending.send(session, draft)
    assert (doc.status, doc.ref) == ("failed", FIRST) and "535" in doc.error
    assert archive.absolute(doc.pdf_file).exists()
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    assert sending.send(session, draft).ref == "SRM/R18/002"
    assert len(handler.envelopes) == 1


# ---- R2: only real events write history ------------------------------------------


def _state(session, draft):
    return (
        _count(session, Document),
        _count(session, DocumentFile),
        [(p, p.read_bytes()) for p in _archive_files()],
        refs.suggest_ref(session, draft.project),
        session.scalar(
            text("SELECT coalesce(max(last_value), 0) FROM project_ref_sequence")
        ),
    )


def _preview(session, draft, tmp_path):
    sending.preview(session, draft, tmp_path / "preview")


def _style_preview(session, draft, tmp_path):
    style = letter_style.load_style(session, "en")
    mts.render_style_preview(session, "en", style, tmp_path / "style")


def _sample_render(session, draft, tmp_path):
    mt = draft.message_type
    mts.render_sample(session, mt, mt.templates[0], tmp_path / "sample")


def _export(session, draft, tmp_path):
    transfer.export_workbook(session)


def _import(session, draft, tmp_path):
    transfer.import_workbook(session, transfer.export_workbook(session))


def _edit_project(session, draft, tmp_path):
    project = draft.project
    directory.update_project(
        session, project, "Marina Tower 2", project.code, "notes", "active", {}
    )
    session.commit()


def _edit_recipient(session, draft, tmp_path):
    directory.update_recipient(session, draft.recipient, "SEWA 2", "New address")
    session.commit()


def _duplicate_warning(session, draft, tmp_path):
    with pytest.raises(sending.DuplicateSendError):
        sending.send(session, draft)


@pytest.mark.parametrize(
    "action",
    [
        _preview,
        _style_preview,
        _sample_render,
        _export,
        _import,
        _edit_project,
        _edit_recipient,
        _duplicate_warning,
    ],
)
def test_other_actions_never_touch_the_history_or_the_numbers(
    session, draft, tmp_path, action
):
    mts.update_message_type(session, draft.message_type, "NOC", "", True)
    draft.params = {"amount": "10", "due_date": dt.date(2027, 1, 15)}
    sending.send(session, draft)
    before = _state(session, draft)
    action(session, draft, tmp_path)
    assert _state(session, draft) == before


# ---- R3: upload a file to a letter --------------------------------------------------

PDF = b"%PDF-1.4\n1 0 obj\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
JPG = b"\xff\xd8\xff\xe0" + b"0" * 20


def _docx_bytes(with_document: bool = True) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("word/document.xml" if with_document else "x.xml", "<a/>")
    return buffer.getvalue()


@pytest.fixture
def letter(session, draft) -> Document:
    return sending.send(session, draft)


def _facts(doc: Document):
    return (doc.ref, doc.status, doc.doc_date, doc.sent_at, doc.pdf_file, doc.error)


@pytest.mark.parametrize(
    "name, content",
    [
        ("scan.pdf", PDF),
        ("letter.docx", _docx_bytes()),
        ("photo.jpg", JPG),
        ("photo.jpeg", JPG),
        ("SIGNED.PNG", PNG),
    ],
)
def test_each_allowed_type_is_stored_next_to_the_letter(session, letter, name, content):
    before = _facts(letter)
    upload = uploads.add_upload(session, letter, name, content)
    assert upload.original_name == name and upload.size == len(content)
    path = archive.absolute(upload.file)
    assert path.read_bytes() == content
    assert path.parent == archive.absolute(letter.pdf_file).parent
    assert path.name.startswith("SRM_R18_001-upload-1-")
    assert path.suffix == "." + name.rsplit(".", 1)[1].lower()
    assert uploads.list_uploads(session, letter) == [upload]
    assert _facts(letter) == before  # the letter itself never changes


def test_uploads_are_listed_newest_first(session, letter):
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        uploads.add_upload(session, letter, name, PDF)
    assert [u.original_name for u in uploads.list_uploads(session, letter)] == [
        "c.pdf",
        "b.pdf",
        "a.pdf",
    ]


def test_uploads_of_one_letter_are_not_listed_under_another(session, draft, letter):
    other = sending.send(session, draft, allow_duplicate=True)
    uploads.add_upload(session, letter, "a.pdf", PDF)
    assert uploads.list_uploads(session, other) == []


@pytest.mark.parametrize(
    "name, content, message",
    [
        ("notes.txt", b"hello", "Only PDF, Word"),
        ("malware.exe", b"MZ", "Only PDF, Word"),
        ("noextension", PDF, "Only PDF, Word"),
        ("old.doc", PDF, "Only PDF, Word"),
        ("empty.pdf", b"", "The file is empty."),
        ("big.pdf", PDF + b"0" * uploads.MAX_BYTES, "larger than 20 MB"),
        ("fake.pdf", b"hello", "does not look like a real PDF"),
        ("fake.png", PDF, "does not look like a real PNG"),
        ("fake.jpg", PNG, "does not look like a real JPG"),
        ("locked.docx", b"\xd0\xcf\x11\xe0 old office", "password cannot be uploaded"),
        ("hollow.docx", _docx_bytes(False), "does not look like a real Word"),
    ],
)
def test_a_refused_file_stores_nothing(session, letter, name, content, message):
    files = _archive_files()
    with pytest.raises(ValueError, match=message):
        uploads.add_upload(session, letter, name, content)
    assert _count(session, DocumentFile) == 0
    assert _archive_files() == files


def test_a_corrupt_docx_is_refused_not_a_crash(session, letter):
    for content in (b"PK\x03\x04 broken zip", b"PK" + b"\x00" * 40):
        with pytest.raises(ValueError, match="real Word"):
            uploads.add_upload(session, letter, "bad.docx", content)
    assert _count(session, DocumentFile) == 0


def test_exactly_20_mb_is_allowed(session, letter):
    content = PDF + b"0" * (uploads.MAX_BYTES - len(PDF))
    assert (
        uploads.add_upload(session, letter, "big.pdf", content).size == 20 * 1024 * 1024
    )


def test_the_same_name_twice_gives_two_files(session, letter):
    first = uploads.add_upload(session, letter, "scan.pdf", PDF)
    second = uploads.add_upload(session, letter, "scan.pdf", PDF + b"2")
    assert first.file != second.file
    assert second.original_name == "scan.pdf"
    assert archive.absolute(first.file).read_bytes() == PDF
    assert archive.absolute(second.file).read_bytes() == PDF + b"2"
    assert "-upload-2-" in second.file


def test_a_file_already_on_disk_is_never_overwritten(session, letter):
    folder = archive.absolute(letter.pdf_file).parent
    stray = folder / "SRM_R18_001-upload-1-scan.pdf"  # not in the database
    stray.write_bytes(b"stray")
    upload = uploads.add_upload(session, letter, "scan.pdf", PDF)
    assert stray.read_bytes() == b"stray"
    assert archive.absolute(upload.file).read_bytes() == PDF
    assert "-upload-2-" in upload.file


@pytest.mark.parametrize(
    "name, shown, disk_part",
    [
        ("كتاب الموقع.pdf", "كتاب الموقع.pdf", "كتاب الموقع"),
        ("x" * 200 + ".pdf", "x" * 200 + ".pdf", "x" * uploads.MAX_DISK_NAME),
        ("CON.pdf", "CON.pdf", "_CON"),
        ("..\\x.pdf", "x.pdf", "-x."),
        ("C:\\Users\\me\\a:b.pdf", "a:b.pdf", "a_b"),
        ("a\x00b\x1f.pdf", "ab.pdf", "-ab."),
    ],
)
def test_awkward_names_are_stored_safely_and_shown_as_typed(
    session, letter, name, shown, disk_part
):
    upload = uploads.add_upload(session, letter, name, PDF)
    assert upload.original_name == shown
    path = archive.absolute(upload.file)
    assert path.exists() and disk_part in path.name
    assert path.parent == archive.absolute(letter.pdf_file).parent


def test_a_long_name_is_cut_in_the_list_but_the_file_name_stays_short(session, letter):
    name = "y" * 300 + ".pdf"
    upload = uploads.add_upload(session, letter, name, PDF)
    assert len(upload.original_name) == 255
    assert len(archive.absolute(upload.file).name) < 90


def test_an_old_letter_gets_its_uploads_in_its_old_folder(session, letter):
    old = "Acme/Marina Tower/2025/SRM_R18_000.pdf"
    letter.pdf_file = old
    session.commit()
    upload = uploads.add_upload(session, letter, "scan.pdf", PDF)
    assert upload.file.startswith("Acme/Marina Tower/2025/SRM_R18_001-upload-1-")
    assert archive.absolute(upload.file).exists()


def test_a_letter_without_files_gets_the_standard_folder(session, letter):
    letter.pdf_file = letter.docx_file = ""
    session.commit()
    upload = uploads.add_upload(session, letter, "scan.pdf", PDF)
    assert upload.file.startswith("Marina Tower/2026/SRM_R18_001-upload-1-")


def test_a_failing_commit_removes_the_file_and_stores_nothing(
    session, letter, monkeypatch
):
    files = _archive_files()
    with monkeypatch.context() as m:
        m.setattr(session, "commit", _raiser(OSError("database is locked")))
        with pytest.raises(ValueError, match="could not be saved"):
            uploads.add_upload(session, letter, "scan.pdf", PDF)
    assert _archive_files() == files
    assert _count(session, DocumentFile) == 0
    assert uploads.add_upload(session, letter, "scan.pdf", PDF).id  # still usable


def test_a_part_written_file_is_removed_when_the_disk_is_full(
    session, letter, monkeypatch
):
    real_open = Path.open

    class Full:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def write(self, _content):
            raise OSError("disk full")

    def open_then_fail(self, mode="r", *args, **kwargs):
        if mode == "xb":
            real_open(self, mode).close()  # the file now exists, as if half written
            return Full()
        return real_open(self, mode, *args, **kwargs)

    files = _archive_files()
    with monkeypatch.context() as m:
        m.setattr(Path, "open", open_then_fail)
        with pytest.raises(ValueError, match="disk full"):
            uploads.add_upload(session, letter, "scan.pdf", PDF)
    assert _archive_files() == files
    assert _count(session, DocumentFile) == 0


def test_an_upload_is_part_of_the_backup_and_comes_back_on_restore(
    engine, session, letter, tmp_path
):
    upload = uploads.add_upload(session, letter, "scan.pdf", PDF)
    session.commit()
    (tmp_path / "out").mkdir()
    made = backup.run_backup(engine, tmp_path / "out")
    archive.absolute(upload.file).unlink()
    engine.dispose()
    backup.restore_backup(made)
    assert archive.absolute(upload.file).read_bytes() == PDF
    restored = make_engine(data_dir() / "secretary.db")
    with session_scope(restored) as s:
        assert s.scalars(select(DocumentFile.file)).all() == [upload.file]
    restored.dispose()


# ---- R3 and R4 in the pages ---------------------------------------------------------


@pytest.fixture
def pages_data():
    """One letter in the database the pages use (the data folder)."""
    install_letters("en")
    ui_engine = make_engine()
    init_db(ui_engine)
    with session_scope(ui_engine) as s:
        project = directory.create_project(
            s, "Marina Tower", "R18", details={"client_name": "Acme"}
        )
        directory.create_recipient(s, "SEWA", "PO Box 1")
        mt = mts.create_message_type(s, "NOC", "en", tracked_as_invoice=True)
        mts.update_template_texts(
            s, mt.templates[0], "NOC {{ project.name }}", "Dear {{ recipient.name }}"
        )
        ui_draft = sending.Draft(
            project=project,
            message_type=mt,
            language="en",
            date=TODAY,
            recipient=s.scalars(select(Recipient)).one(),
            params={"amount": "10", "due_date": dt.date(2027, 1, 15)},
            send_email=False,
        )
        sending.send(s, ui_draft)
    ui_engine.dispose()


def _page(name):
    at = AppTest.from_file(str(PAGES / name), default_timeout=30).run()
    assert not at.exception
    return at


def _press_upload(at):
    next(b for b in at.button if b.label == "Upload").click().run()
    assert not at.exception


def _stored_files() -> list[str]:
    engine = make_engine()
    with session_scope(engine) as s:
        names = list(s.scalars(select(DocumentFile.original_name)))
    engine.dispose()
    return names


@pytest.mark.parametrize("page", ["send_log.py", "timeline.py"])
def test_a_file_is_uploaded_from_the_letter_details(pages_data, page):
    at = _page(page)
    assert any("No files uploaded yet." in c.value for c in at.caption)
    assert any("Uploaded files cannot be deleted." in c.value for c in at.caption)
    at.get("file_uploader")[0].upload("scan.pdf", PDF, "application/pdf")
    _press_upload(at)
    assert any("The file was added to SRM/R18/001." in s.value for s in at.success)
    assert _stored_files() == ["scan.pdf"]
    assert any(t.value.startswith("scan.pdf (1 KB, ") for t in at.get("text"))
    assert [d.label for d in at.get("download_button") if d.label == "Download"] == [
        "Download"
    ]
    assert not at.get("file_uploader")[0].value  # the picker is empty again


@pytest.mark.parametrize("page", ["send_log.py", "timeline.py"])
def test_a_refused_file_shows_the_reason_and_stores_nothing(pages_data, page):
    at = _page(page)
    # the picker itself already refuses other extensions, so the page only meets
    # files whose content is wrong or empty
    at.get("file_uploader")[0].upload("fake.pdf", b"hello", "application/pdf")
    _press_upload(at)
    assert any("real PDF" in e.value for e in at.error)
    at.get("file_uploader")[0].upload("empty.png", b"", "image/png")
    _press_upload(at)
    assert any("The file is empty." in e.value for e in at.error)
    assert _stored_files() == []


@pytest.mark.parametrize("page", ["send_log.py", "timeline.py"])
def test_upload_with_no_file_chosen_asks_for_one(pages_data, page):
    at = _page(page)
    _press_upload(at)
    assert any("Choose a file first." in e.value for e in at.error)
    assert _stored_files() == []


def test_a_repeated_run_with_the_same_file_stores_it_once(pages_data, monkeypatch):
    monkeypatch.setattr(common, "flash", lambda *_args: None)
    monkeypatch.setattr(st, "rerun", lambda: None)  # the picker keeps its file
    at = _page("send_log.py")
    at.get("file_uploader")[0].upload("scan.pdf", PDF, "application/pdf")
    _press_upload(at)
    _press_upload(at)
    assert _stored_files() == ["scan.pdf"]


@pytest.mark.parametrize("page", ["send_log.py", "timeline.py"])
def test_an_upload_missing_from_the_archive_does_not_break_the_page(pages_data, page):
    at = _page(page)
    at.get("file_uploader")[0].upload("scan.pdf", PDF, "application/pdf")
    _press_upload(at)
    next(p for p in _archive_files() if "upload" in p.name).unlink()
    at = _page(page)
    assert any("missing from the archive" in c.value for c in at.caption)
    assert not [d for d in at.get("download_button") if d.label == "Download"]


@pytest.mark.parametrize("page", ["send_log.py", "timeline.py"])
def test_the_details_have_no_way_to_delete_edit_or_replace(pages_data, page):
    at = _page(page)
    labels = [b.label.lower() for b in at.button]
    for word in ("delete", "remove", "edit", "replace"):
        assert not [label for label in labels if word in label]
    assert labels.count("upload") == 1


@pytest.mark.parametrize("page", ["send_log.py", "timeline.py"])
def test_an_upload_changes_no_row_of_the_tables(pages_data, page):
    before = _page(page).dataframe[0].value.to_dict()
    at = _page(page)
    at.get("file_uploader")[0].upload("scan.pdf", PDF, "application/pdf")
    _press_upload(at)
    assert at.dataframe[0].value.to_dict() == before


# ---- R1 in the pages -----------------------------------------------------------------


def _empty_database_with_one_project():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        directory.create_project(s, "Marina Tower", "R18")
        directory.create_recipient(s, "SEWA", "PO Box 1")
        mt = mts.create_message_type(s, "NOC", "en", tracked_as_invoice=True)
        mts.update_template_texts(
            s, mt.templates[0], "NOC", "Dear {{ recipient.name }}"
        )
    engine.dispose()


def test_a_failed_download_softcopy_leaves_no_row_in_any_history_page(monkeypatch):
    install_letters("en")
    _empty_database_with_one_project()
    monkeypatch.setattr(
        documents, "convert_to_pdf", _raiser(documents.RenderError("Word crashed"))
    )
    at = _page("send.py")
    at.selectbox(key="send_recipient").select(1).run()
    at.text_input(key="amount0_1").input("1,500").run()
    next(b for b in at.button if b.label == "Download softcopy").click().run()
    assert not at.exception
    assert any("Nothing was saved." in e.value for e in at.error)
    assert any("Word crashed" in e.value for e in at.error)
    assert not at.get("download_button")
    assert any("Nothing here yet." in i.value for i in _page("send_log.py").info)
    assert any("Nothing sent here yet." in i.value for i in _page("timeline.py").info)
    assert any("No invoices here yet." in i.value for i in _page("invoices.py").info)

    monkeypatch.setattr(documents, "convert_to_pdf", _fake_pdf)
    next(b for b in at.button if b.label == "Download softcopy").click().run()
    assert any("Reference SRM/R18/001" in s.value for s in at.success)


def test_an_old_failed_row_is_still_in_the_send_log(pages_data):
    engine = make_engine()
    with session_scope(engine) as s:
        old = s.scalars(select(Document)).one()
        s.add(
            Document(
                ref="SRM/R18/000",
                message_type_id=old.message_type_id,
                project_id=old.project_id,
                language="en",
                doc_date=TODAY,
                status="failed",
                error="Word crashed",
            )
        )
    engine.dispose()
    table = _page("send_log.py").dataframe[0].value
    assert set(table["Ref"]) == {"SRM/R18/000", FIRST}
    assert "Failed" in set(table["Status"])


# ---- R5: the upgrade keeps everything --------------------------------------------------


def _sql(conn, sql: str) -> None:
    conn.execute(text(sql))


def _database_at_0013(engine) -> None:
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0013")
        _sql(
            conn,
            "INSERT INTO message_type (id, name, tracked_as_invoice, default_cc, "
            "ref_format, ref_scope, archived, created_at) "
            "VALUES (1, 'NOC', 1, '', '', 'continuous', 0, '2026-01-01')",
        )
        _sql(
            conn,
            "INSERT INTO project (id, name, code, notes, status, custom_values, "
            "archived, created_at, client_name) VALUES (1, 'Tower', 'R1', '', "
            "'active', '{}', 0, '2026-01-01', 'Acme')",
        )
        _sql(conn, "INSERT INTO project_ref_sequence VALUES (1, 3)")
        for did, status in ((1, "sent"), (2, "failed")):
            _sql(
                conn,
                "INSERT INTO document (id, ref, message_type_id, client_name, "
                "project_id, language, doc_date, params, subject, body, "
                "to_addresses, cc_addresses, bcc_address, official, status, error, "
                f"docx_file, pdf_file, created_at) VALUES ({did}, 'SRM/R1/00{did}', 1, "
                "'Acme', 1, 'en', '2026-01-02', '{}', 'Old', 'Body', '[]', '[]', '', "
                f"1, '{status}', '', '', '', '2026-01-02 10:00:00')",
            )
        _sql(
            conn,
            "INSERT INTO invoice (id, document_id, amount, due_date, created_at) "
            "VALUES (7, 1, '5', '2099-02-01', '2026-01-02')",
        )


def _rows(engine, sql: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql))]


_EVERYTHING = (
    "SELECT * FROM document ORDER BY id",
    "SELECT * FROM invoice ORDER BY id",
    "SELECT * FROM project_ref_sequence ORDER BY project_id",
)


@pytest.fixture
def old_engine(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    _database_at_0013(engine)
    yield engine
    engine.dispose()


def test_the_upgrade_keeps_every_row_and_starts_with_no_uploads(old_engine, tmp_path):
    before = [_rows(old_engine, sql) for sql in _EVERYTHING]
    init_db(old_engine)
    assert [_rows(old_engine, sql) for sql in _EVERYTHING] == before
    assert _rows(old_engine, "SELECT status FROM document ORDER BY id") == [
        ("sent",),
        ("failed",),
    ]
    assert _rows(old_engine, "SELECT count(*) FROM document_file") == [(0,)]
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0015",)]
    assert (tmp_path / "old.db.before-0015.bak").exists()
    index = {i["name"] for i in inspect(old_engine).get_indexes("document_file")}
    assert index == {"ix_document_file_document"}
    assert _rows(old_engine, "PRAGMA foreign_key_check") == []


def test_a_failed_upgrade_leaves_0013_and_a_retry_works(old_engine):
    with old_engine.begin() as conn:  # makes the new table's creation fail
        _sql(conn, "CREATE TABLE document_file (x INTEGER)")
    with pytest.raises(Exception, match="document_file"):
        init_db(old_engine)
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0013",)]
    assert _rows(old_engine, "SELECT count(*) FROM document") == [(2,)]
    with old_engine.begin() as conn:
        _sql(conn, "DROP TABLE document_file")
    init_db(old_engine)
    assert _rows(old_engine, "SELECT version_num FROM alembic_version") == [("0015",)]
    assert _rows(old_engine, "SELECT count(*) FROM document_file") == [(0,)]


def test_going_back_is_not_supported(old_engine):
    init_db(old_engine)
    with old_engine.begin() as conn, pytest.raises(NotImplementedError):
        command.downgrade(alembic_config(conn), "0013")


def test_a_new_database_has_the_uploads_table(tmp_path):
    fresh = make_engine(tmp_path / "fresh.db")
    init_db(fresh)
    assert "document_file" in set(inspect(fresh).get_table_names())
    fresh.dispose()
