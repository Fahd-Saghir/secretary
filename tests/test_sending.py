import datetime as dt
import smtplib
from pathlib import Path

import pytest
from sqlalchemy import func, select

from secretary.db.models import Document
from secretary.services import (
    archive,
    custom_fields,
    directory,
    documents,
    refs,
    sending,
    smtp,
)
from secretary.services import message_types as mts
from secretary.services.settings import SmtpSettings, save_smtp

SAMPLES = Path(__file__).parent.parent / "examples" / "templates"
TODAY = dt.date(2026, 12, 4)


@pytest.fixture(autouse=True)
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    monkeypatch.setattr(documents, "word_available", lambda: True)

    def fake_pdf(docx_path, pdf_path, timeout=0):
        Path(pdf_path).write_bytes(b"%PDF-1.4 fake")
        return Path(pdf_path)

    monkeypatch.setattr(documents, "convert_to_pdf", fake_pdf)


@pytest.fixture
def setup(session, smtp_server):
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
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, client, "Marina Tower")
    contact = directory.create_contact(session, client, "Sam Carter", "sam@x.com")

    mt = mts.create_message_type(session, "NOC", "noc", "editable", "en", "ar")
    mts.add_field(session, mt, "Work Description", "long_text", required=True)
    mts.add_field(session, mt, "Valid Until", "date")
    for template, sample in zip(mt.templates, ("en", "ar"), strict=True):
        mts.store_template_file(
            session, template, (SAMPLES / f"sample_noc_{sample}.docx").read_bytes()
        )
        mts.update_template_texts(
            session,
            template,
            "NOC - {{ project.name }}",
            "Dear {{ contact.name }}, ref {{ ref }}",
        )
    session.commit()

    draft = sending.Draft(
        client=client,
        project=project,
        message_type=mt,
        language="en",
        contacts=[contact],
        date=TODAY,
        params={"work_description": "Cabling\nTesting"},
    )
    return handler, draft


def test_successful_send_attaches_pdf_bcc_archives_and_logs(session, setup):
    handler, draft = setup
    doc = sending.send(session, draft)

    assert (doc.status, doc.error) == ("sent", "")
    assert doc.ref == "01-0001" and doc.sent_at is not None
    assert doc.subject == "NOC - Marina Tower"
    assert doc.body == "Dear Sam Carter, ref 01-0001"
    assert doc.params["work_description"] == "Cabling\nTesting"

    (envelope,) = handler.envelopes
    assert set(envelope.rcpt_tos) == {"sam@x.com", "archive@test.com"}
    raw = envelope.content.decode("utf-8", errors="replace")
    assert "archive@test.com" not in raw.split("\r\n\r\n")[0]  # BCC not in headers
    assert "application/pdf" in raw and "01-0001.pdf" in raw

    assert archive.absolute(doc.docx_file).exists()
    assert archive.absolute(doc.pdf_file).exists()
    assert doc.docx_file == "Acme/Marina Tower/2026/01-0001.docx"


def test_refs_increase_per_send_and_are_unique(session, setup):
    _, draft = setup
    first = sending.send(session, draft)
    second = sending.send(session, draft, allow_duplicate=True)
    assert (first.ref, second.ref) == ("01-0001", "01-0002")
    assert (
        refs.suggest_ref(session, draft.message_type, draft.client, TODAY) == "01-0003"
    )


def test_arabic_message_is_sent_as_rtl_html(session, setup):
    handler, draft = setup
    draft.language = "ar"
    draft.body = "مرحبا <b>\nسطر ثان"
    doc = sending.send(session, draft)
    assert doc.status == "sent"
    raw = handler.envelopes[0].content.decode("utf-8", errors="replace")
    assert 'dir="rtl"' in raw or 'dir=3D"rtl"' in raw
    assert "&lt;b&gt;" in raw  # user text is escaped in the HTML part


def test_invalid_draft_does_not_burn_a_ref(session, setup):
    _, draft = setup
    draft.params = {}  # required field missing
    with pytest.raises(ValueError, match="required"):
        sending.send(session, draft)
    assert session.scalar(select(func.count()).select_from(Document)) == 0
    assert (
        refs.suggest_ref(session, draft.message_type, draft.client, TODAY) == "01-0001"
    )


def test_missing_password_and_missing_word_fail_before_a_ref_is_used(
    session, setup, monkeypatch
):
    _, draft = setup
    monkeypatch.setattr(smtp, "get_password", lambda login: None)
    with pytest.raises(smtp.MissingPasswordError):
        sending.send(session, draft)
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    monkeypatch.setattr(documents, "word_available", lambda: False)
    with pytest.raises(documents.RenderError, match="Word"):
        sending.send(session, draft)
    assert session.scalar(select(func.count()).select_from(Document)) == 0


def test_smtp_failure_is_logged_and_keeps_the_ref(session, setup, monkeypatch):
    handler, draft = setup
    monkeypatch.setattr(smtp, "get_password", lambda login: "wrong")
    doc = sending.send(session, draft)
    assert doc.status == "failed" and "535" in doc.error
    assert handler.envelopes == []
    assert archive.absolute(doc.pdf_file).exists()  # kept for inspection
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    assert sending.send(session, draft).ref == "01-0002"  # never reused


def test_partly_refused_recipients_are_recorded_as_partial(session, setup):
    handler, draft = setup
    client = draft.client
    draft.contacts.append(directory.create_contact(session, client, "Bad", "bad@x.com"))
    doc = sending.send(session, draft)
    assert doc.status == "partial" and "bad@x.com" in doc.error
    assert handler.envelopes  # the others did receive it


def test_pdf_failure_is_logged_and_nothing_is_sent(session, setup, monkeypatch):
    handler, draft = setup

    def broken(*_args, **_kwargs):
        raise documents.RenderError("Word could not create the PDF: boom")

    monkeypatch.setattr(documents, "convert_to_pdf", broken)
    doc = sending.send(session, draft)
    assert doc.status == "failed" and "boom" in doc.error
    assert handler.envelopes == []


def test_existing_archive_file_is_never_overwritten(session, setup):
    _, draft = setup
    path = archive.absolute("Acme/Marina Tower/2026/01-0001.docx")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"precious")
    doc = sending.send(session, draft)
    assert doc.status == "failed" and "already exist" in doc.error
    assert path.read_bytes() == b"precious"


def test_body_modes(session, setup):
    _, draft = setup
    mt = draft.message_type
    draft.body = "My own text"
    assert sending.render(session, draft, "R1").body == "My own text"  # editable
    mt.body_mode = "fixed"
    assert sending.render(session, draft, "R1").body == "Dear Sam Carter, ref R1"
    mt.body_mode = "free"
    draft.body = None
    with pytest.raises(ValueError, match="empty"):
        sending.render(session, draft, "R1")
    draft.body = "  typed  "
    assert sending.render(session, draft, "R1").body == "typed"


def test_validation_rules(session, setup):
    _, draft = setup
    other = directory.create_client(session, "Other")
    stranger = directory.create_contact(session, other, "X", "x@y.com")

    bad = sending.Draft(**{**draft.__dict__, "contacts": [stranger]})
    with pytest.raises(ValueError, match="not an active contact"):
        sending.render(session, bad, "R")
    bad = sending.Draft(**{**draft.__dict__, "contacts": []})
    with pytest.raises(ValueError, match="at least one contact"):
        sending.render(session, bad, "R")
    bad = sending.Draft(**{**draft.__dict__, "cc": ["nope"]})
    with pytest.raises(ValueError, match="CC"):
        sending.render(session, bad, "R")
    bad = sending.Draft(**{**draft.__dict__, "language": "fr"})
    with pytest.raises(ValueError, match="no fr version"):
        sending.render(session, bad, "R")
    other_project = directory.create_project(session, other, "P")
    bad = sending.Draft(**{**draft.__dict__, "project": other_project})
    with pytest.raises(ValueError, match="does not belong"):
        sending.render(session, bad, "R")
    directory.set_archived(session, draft.client, True)
    with pytest.raises(ValueError, match="active"):
        sending.render(session, draft, "R")


def test_one_ready_language_is_enough(session, setup):
    _, draft = setup
    ar = draft.message_type.templates[1]
    ar.subject_template = ""  # Arabic version broken
    assert mts.ready_languages(session, draft.message_type) == ["en"]
    assert sending.send(session, draft).status == "sent"
    draft.language = "ar"
    with pytest.raises(ValueError, match="not ready"):
        sending.render(session, draft, "R")


def test_multiline_param_cannot_break_the_subject(session, setup):
    _, draft = setup
    draft.message_type.templates[0].subject_template = "NOC {{ work_description }}"
    draft.params = {"work_description": "a\r\nBcc: evil@x.com"}
    assert sending.render(session, draft, "R").subject == "NOC a Bcc: evil@x.com"


def test_project_field_added_later_renders_as_blank(session, setup):
    _, draft = setup
    custom_fields.create_definition(session, "project", "Site", "text")
    draft.message_type.templates[0].subject_template = "NOC {{ project.site }}!"
    assert sending.render(session, draft, "R").subject == "NOC !"


def test_fingerprint_detects_the_same_message(setup):
    _, draft = setup
    same = sending.Draft(**draft.__dict__)
    assert sending.fingerprint(draft) == sending.fingerprint(same)
    same.params = {"work_description": "Different"}
    assert sending.fingerprint(draft) != sending.fingerprint(same)


def test_preview_does_not_reserve_or_log(session, setup, tmp_path):
    _, draft = setup
    rendered, files = sending.preview(session, draft, tmp_path / "p")
    assert rendered.context["ref"] == "01-0001"
    assert files.docx_path.exists() and files.pdf_path.exists()
    assert (
        refs.suggest_ref(session, draft.message_type, draft.client, TODAY) == "01-0001"
    )
    assert session.scalar(select(func.count()).select_from(Document)) == 0


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Acme/Co: <1>", "Acme_Co_ _1_"),
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        ("  ..  ", "_"),
        ("شركة المعمار", "شركة المعمار"),
        ("x" * 200, "x" * archive.MAX_PART),
    ],
)
def test_safe_name(raw, expected):
    assert archive.safe_name(raw) == expected


def test_relative_paths_use_year_and_sanitised_names():
    docx, pdf = archive.relative_paths("A/B", "P:1", dt.date(2027, 1, 2), "R/9")
    assert docx == "A_B/P_1/2027/R_9.docx" and pdf == "A_B/P_1/2027/R_9.pdf"


def test_identical_message_within_minutes_is_refused_unless_confirmed(session, setup):
    _, draft = setup
    first = sending.send(session, draft)
    with pytest.raises(sending.DuplicateSendError, match=first.ref):
        sending.send(session, draft)
    draft.params = {"work_description": "Something different"}
    assert sending.send(session, draft).status == "sent"  # not identical
    draft.params = {"work_description": "Cabling\nTesting"}
    assert sending.send(session, draft, allow_duplicate=True).status == "sent"


def test_a_message_that_is_still_pending_blocks_a_second_send(session, setup):
    _, draft = setup
    sending.send(session, draft)
    doc = session.scalars(select(Document)).one()
    doc.status = "pending"  # as if another tab were still sending it
    session.commit()
    with pytest.raises(sending.DuplicateSendError):
        sending.send(session, draft)


def test_failed_attempts_do_not_block_a_retry(session, setup, monkeypatch):
    _, draft = setup
    monkeypatch.setattr(smtp, "get_password", lambda login: "wrong")
    assert sending.send(session, draft).status == "failed"
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    assert sending.send(session, draft).status == "sent"


def test_crash_mid_send_leaves_a_complete_pending_row(session, setup, monkeypatch):
    _, draft = setup

    def killed(*_args, **_kwargs):
        raise KeyboardInterrupt  # the program is stopped during the PDF step

    monkeypatch.setattr(documents, "convert_to_pdf", killed)
    with pytest.raises(KeyboardInterrupt):
        sending.send(session, draft)
    session.rollback()
    doc = session.scalars(select(Document)).one()
    assert doc.status == "pending"
    assert doc.subject == "NOC - Marina Tower" and doc.body.startswith("Dear Sam")
    assert doc.params["work_description"] == "Cabling\nTesting"


def test_unexpected_error_keeps_the_content(session, setup, monkeypatch):
    _, draft = setup

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(documents, "convert_to_pdf", boom)
    doc = sending.send(session, draft)
    assert doc.status == "failed" and "disk full" in doc.error
    assert doc.subject and doc.body


def test_lost_connection_after_handover_is_uncertain_not_failed(
    session, setup, monkeypatch
):
    _, draft = setup

    def dropped(self, *_args, **_kwargs):
        raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

    monkeypatch.setattr(smtplib.SMTP, "send_message", dropped)
    doc = sending.send(session, draft)
    assert doc.status == "uncertain" and "may have been delivered" in doc.error


def test_word_fill_errors_are_found_before_a_ref_is_used(session, setup, monkeypatch):
    _, draft = setup

    def broken(*_args, **_kwargs):
        raise documents.RenderError("The Word file could not be filled in: boom")

    monkeypatch.setattr(documents, "render_docx", broken)
    with pytest.raises(documents.RenderError, match="boom"):
        sending.send(session, draft)
    assert (
        refs.suggest_ref(session, draft.message_type, draft.client, TODAY) == "01-0001"
    )


def _invoice_type(session, draft):
    mt = draft.message_type
    mts.add_field(session, mt, "Amount", "number")
    mts.add_field(session, mt, "Due", "date")
    mts.set_invoice_tracking(session, mt, True, "amount", "due")
    draft.params = {
        "work_description": "x",
        "amount": "1,250.50",
        "due": dt.date(2027, 1, 15),
    }


def test_sending_an_invoice_creates_the_invoice_record(session, setup):
    from secretary.db.models import Invoice

    _, draft = setup
    _invoice_type(session, draft)
    doc = sending.send(session, draft)
    invoice = session.scalars(select(Invoice)).one()
    assert invoice.document_id == doc.id
    assert (invoice.amount, invoice.due_date) == ("1250.50", dt.date(2027, 1, 15))
    assert invoice.paid_date is None


def test_failed_send_creates_no_invoice(session, setup, monkeypatch):
    from secretary.db.models import Invoice

    _, draft = setup
    _invoice_type(session, draft)
    monkeypatch.setattr(smtp, "get_password", lambda login: "wrong")
    assert sending.send(session, draft).status == "failed"
    assert session.scalar(select(func.count()).select_from(Invoice)) == 0


@pytest.mark.parametrize("amount, message", [("0", "more than zero"), ("-5", "more")])
def test_invoice_needs_a_positive_amount_before_a_ref_is_used(
    session, setup, amount, message
):
    _, draft = setup
    _invoice_type(session, draft)
    draft.params["amount"] = amount
    with pytest.raises(ValueError, match=message):
        sending.send(session, draft)
    assert (
        refs.suggest_ref(session, draft.message_type, draft.client, TODAY) == "01-0001"
    )


def test_non_invoice_types_create_no_invoice(session, setup):
    from secretary.db.models import Invoice

    _, draft = setup
    sending.send(session, draft)
    assert session.scalar(select(func.count()).select_from(Invoice)) == 0


def test_configured_ref_format_is_used_for_sending(session, setup):
    _, draft = setup
    draft.client.abbreviation = "ACME"
    mts.set_ref_format(session, draft.message_type, "{client}-{yyyy}-{seq:3}", "yearly")
    assert sending.send(session, draft).ref == "ACME-2026-001"
