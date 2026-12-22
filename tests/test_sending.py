import datetime as dt
import email
import email.policy
import smtplib
from pathlib import Path

import pytest
from conftest import install_letters
from docx import Document as WordDocument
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
    project = directory.create_project(session, client, "Marina Tower", "R18")
    authority = directory.create_authority(session, "SEWA", "PO Box 1\nSharjah")
    contact = directory.create_contact(
        session, authority, "Plan Drawer", "Sam Carter", "sam@x.com"
    )

    mt = mts.create_message_type(session, "NOC", "en", "ar")
    install_letters("en", "ar")
    for template in mt.templates:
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
        authority=authority,
        contacts=[contact],
        date=TODAY,
    )
    return handler, draft


def test_successful_send_attaches_pdf_bcc_archives_and_logs(session, setup):
    handler, draft = setup
    doc = sending.send(session, draft)

    assert (doc.status, doc.error) == ("sent", "")
    assert doc.ref == "SRM/R18/001" and doc.sent_at is not None
    assert doc.subject == "NOC - Marina Tower"
    assert doc.body == "Dear Sam Carter, ref SRM/R18/001"
    assert doc.params == {}

    (envelope,) = handler.envelopes
    assert set(envelope.rcpt_tos) == {"sam@x.com", "archive@test.com"}
    raw = envelope.content.decode("utf-8", errors="replace")
    assert "archive@test.com" not in raw.split("\r\n\r\n")[0]  # BCC not in headers
    assert "application/pdf" in raw and "SRM_R18_001.pdf" in raw

    assert archive.absolute(doc.docx_file).exists()
    assert archive.absolute(doc.pdf_file).exists()
    assert doc.docx_file == "Acme/Marina Tower/2026/SRM_R18_001.docx"


def test_pdf_only_archives_and_logs_without_emailing(session, setup, monkeypatch):
    handler, draft = setup
    monkeypatch.setattr(smtp, "get_password", lambda login: None)  # no password at all
    draft.send_email = False
    doc = sending.send(session, draft)

    assert (doc.status, doc.error, doc.sent_at) == ("generated", "", None)
    assert doc.ref == "SRM/R18/001" and doc.bcc_address == ""
    assert handler.envelopes == []
    assert archive.absolute(doc.pdf_file).exists()
    assert archive.absolute(doc.docx_file).exists()
    assert sending.STATUS_LABELS["generated"] in sending.STATUS_LABELS.values()

    # the same reference counter is shared with emailed letters
    draft.send_email = True
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    assert sending.send(session, draft, allow_duplicate=True).ref == "SRM/R18/002"


def test_pdf_only_needs_no_contact_and_ignores_cc(session, setup):
    _, draft = setup
    draft.send_email, draft.contacts, draft.cc = False, [], ["not-an-email"]
    doc = sending.send(session, draft)
    assert (doc.status, doc.to_addresses, doc.cc_addresses) == ("generated", [], [])
    assert doc.authority_id == draft.authority.id and doc.contacts == []
    draft.send_email = True
    with pytest.raises(ValueError, match="at least one contact"):
        sending.send(session, draft)


def test_refs_increase_per_send_and_are_unique(session, setup):
    _, draft = setup
    first = sending.send(session, draft)
    second = sending.send(session, draft, allow_duplicate=True)
    assert (first.ref, second.ref) == ("SRM/R18/001", "SRM/R18/002")
    assert refs.suggest_ref(session, draft.project) == "SRM/R18/003"


def test_arabic_message_is_sent_as_rtl_html(session, setup):
    handler, draft = setup
    draft.language = "ar"
    draft.body = "مرحبا <b>\nسطر ثان"
    doc = sending.send(session, draft)
    assert doc.status == "sent"
    parsed = email.message_from_bytes(
        handler.envelopes[0].content, policy=email.policy.default
    )
    assert 'dir="rtl"' in parsed.get_body(("html",)).get_content()
    text = parsed.get_body(("plain",)).get_content()
    assert "المحترم" in text  # the Arabic cover note, not the letter text
    assert "سطر ثان" not in text  # the letter text stays in the PDF only


def test_invalid_draft_does_not_burn_a_ref(session, setup):
    _, draft = setup
    draft.contacts = []
    with pytest.raises(ValueError, match="at least one contact"):
        sending.send(session, draft)
    assert session.scalar(select(func.count()).select_from(Document)) == 0
    assert refs.suggest_ref(session, draft.project) == "SRM/R18/001"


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
    assert sending.send(session, draft).ref == "SRM/R18/002"  # never reused


def test_partly_refused_recipients_are_recorded_as_partial(session, setup):
    handler, draft = setup
    draft.contacts.append(
        directory.create_contact(session, draft.authority, "Bad", "", "bad@x.com")
    )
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
    path = archive.absolute("Acme/Marina Tower/2026/SRM_R18_001.docx")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"precious")
    doc = sending.send(session, draft)
    assert doc.status == "failed" and "already exist" in doc.error
    assert path.read_bytes() == b"precious"


def _letter_text(doc):
    word = WordDocument(str(archive.absolute(doc.docx_file)))
    return "\n".join(p.text for p in word.paragraphs)


def test_text_defaults_to_the_fixed_text_and_can_be_edited_per_letter(session, setup):
    _, draft = setup
    assert sending.render(session, draft, "R1").body == "Dear Sam Carter, ref R1"
    draft.body = "  typed  "
    assert sending.render(session, draft, "R1").body == "typed"
    draft.body = "   "
    with pytest.raises(ValueError, match="empty"):
        sending.render(session, draft, "R1")


def test_edited_text_is_what_gets_sent_and_logged(session, setup):
    handler, draft = setup
    draft.body = "Custom words"
    doc = sending.send(session, draft)
    assert doc.body == "Custom words"
    raw = handler.envelopes[0].content.decode("utf-8", "replace")
    assert "Custom words" not in raw  # the email is only a short cover note
    assert f"letter {doc.ref}" in raw
    assert "Custom words" in _letter_text(doc)


def test_client_address_is_in_the_rendered_letter(session, setup):
    _, draft = setup
    draft.client.address = "Dubai\nUAE"
    rendered = sending.render(session, draft, "R1")
    assert rendered.context["client"]["address"] == "Dubai\nUAE"


def test_the_recipient_block_is_in_the_rendered_letter(session, setup):
    _, draft = setup
    text = _letter_text(sending.send(session, draft))
    assert "To: Plan Drawer – Sam Carter\nSEWA\nPO Box 1\nSharjah" in text


def test_missing_letter_template_blocks_the_send(session, setup):
    _, draft = setup
    mts.letter_path("en").unlink()
    with pytest.raises(ValueError, match="no letter template"):
        sending.send(session, draft)
    assert session.scalar(select(func.count()).select_from(Document)) == 0


def test_validation_rules(session, setup):
    _, draft = setup
    gone = directory.create_contact(session, draft.authority, "X", "", "x@y.com")
    gone.archived = True

    bad = sending.Draft(**{**draft.__dict__, "contacts": [gone]})
    with pytest.raises(ValueError, match="X is archived"):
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
    directory.set_archived(session, draft.client, True)
    with pytest.raises(ValueError, match="active"):
        sending.render(session, draft, "R")


def _other_authority(session):
    other = directory.create_authority(session, "DEWA")
    contact = directory.create_contact(session, other, "Clerk", "Ann", "ann@x.com")
    return other, contact


def test_every_chosen_contact_gets_the_email_and_the_log_names_them(session, setup):
    handler, draft = setup
    second = directory.create_contact(
        session, draft.authority, "Chief", "", "chief@x.com"
    )
    draft.contacts.append(second)
    doc = sending.send(session, draft)
    assert doc.status == "sent"
    assert doc.to_addresses == ["sam@x.com", "chief@x.com"]
    assert doc.authority.name == "SEWA"
    assert [directory.contact_label(c) for c in doc.contacts] == [
        "Plan Drawer – Sam Carter",
        "Chief",
    ]
    (envelope,) = handler.envelopes
    assert {"sam@x.com", "chief@x.com"} <= set(envelope.rcpt_tos)


def test_a_shared_mailbox_is_addressed_once(session, setup):
    _, draft = setup
    shared = directory.create_contact(
        session, draft.authority, "Deputy", "", "sam@x.com"
    )
    draft.contacts.append(shared)
    doc = sending.send(session, draft)
    assert doc.to_addresses == ["sam@x.com"]


def test_a_contact_without_an_email_stops_an_email_before_a_ref_is_used(session, setup):
    handler, draft = setup
    draft.contacts.append(directory.create_contact(session, draft.authority, "Chief"))
    with pytest.raises(ValueError, match="Chief has no email address"):
        sending.send(session, draft)
    assert handler.envelopes == []
    assert session.scalar(select(func.count()).select_from(Document)) == 0
    assert refs.suggest_ref(session, draft.project) == "SRM/R18/001"


def test_pdf_only_is_fine_with_a_contact_that_has_no_email(session, setup):
    _, draft = setup
    draft.send_email = False
    draft.contacts = [directory.create_contact(session, draft.authority, "Chief")]
    doc = sending.send(session, draft)
    assert (doc.status, doc.to_addresses) == ("generated", [])
    assert [c.title for c in doc.contacts] == ["Chief"]


def test_pdf_only_may_have_no_authority_at_all(session, setup):
    _, draft = setup
    draft.send_email, draft.authority, draft.contacts = False, None, []
    doc = sending.send(session, draft)
    assert (doc.status, doc.authority_id, doc.contacts) == ("generated", None, [])
    assert "To: " in _letter_text(doc)  # the recipient fields are simply empty
    draft.send_email = True
    with pytest.raises(ValueError, match="at least one contact"):
        sending.render(session, draft, "R")


def test_contacts_need_their_authority_and_it_must_be_active(session, setup):
    _, draft = setup
    other, stranger = _other_authority(session)

    bad = sending.Draft(**{**draft.__dict__, "contacts": [stranger]})
    with pytest.raises(ValueError, match="Clerk – Ann is not a contact of SEWA"):
        sending.render(session, bad, "R")
    bad = sending.Draft(**{**draft.__dict__, "authority": None})
    with pytest.raises(ValueError, match="Choose an authority first"):
        sending.render(session, bad, "R")
    directory.set_archived(session, other, True)
    bad = sending.Draft(**{**draft.__dict__, "authority": other, "contacts": []})
    with pytest.raises(ValueError, match="'DEWA' is archived"):
        sending.render(session, bad, "R")


def test_the_fingerprint_changes_with_the_authority(session, setup):
    _, draft = setup
    other, _ = _other_authority(session)
    changed = sending.Draft(**{**draft.__dict__, "authority": other})
    assert sending.fingerprint(changed) != sending.fingerprint(draft)


def test_the_same_letter_to_another_authority_is_not_a_duplicate(session, setup):
    _, draft = setup
    sending.send(session, draft)
    with pytest.raises(sending.DuplicateSendError):
        sending.send(session, draft)
    other, _ = _other_authority(session)
    elsewhere = sending.Draft(**{**draft.__dict__, "authority": other, "contacts": []})
    elsewhere.send_email = False
    assert sending.send(session, elsewhere).authority_id == other.id


def test_recent_documents_load_the_authority_and_contacts(session, setup):
    _, draft = setup
    sending.send(session, draft)
    (doc,) = sending.recent_documents(session)
    assert doc.authority.name == "SEWA"
    assert [c.email for c in doc.contacts] == ["sam@x.com"]


def test_a_letter_can_be_sent_without_a_client_or_any_links(session, setup):
    _, draft = setup
    loose = directory.create_project(session, None, "Loose", "L1")
    draft.client, draft.project = None, loose
    doc = sending.send(session, draft)
    assert (doc.status, doc.client_id, doc.ref) == ("sent", None, "SRM/L1/001")
    assert doc.docx_file.startswith("No client/Loose/")
    assert sending.send(session, draft, allow_duplicate=True).ref == "SRM/L1/002"


def test_one_ready_language_is_enough(session, setup):
    _, draft = setup
    ar = draft.message_type.templates[1]
    ar.subject_template = ""  # Arabic version broken
    assert mts.ready_languages(draft.message_type) == ["en"]
    assert sending.send(session, draft).status == "sent"
    draft.language = "ar"
    with pytest.raises(ValueError, match="not ready"):
        sending.render(session, draft, "R")


def test_multiline_value_cannot_break_the_subject(session, setup):
    _, draft = setup
    draft.client.name = "Acme\r\nBcc: evil@x.com"
    draft.message_type.templates[0].subject_template = "NOC {{ client.name }}"
    assert sending.render(session, draft, "R").subject == "NOC Acme Bcc: evil@x.com"


def test_project_field_added_later_renders_as_blank(session, setup):
    _, draft = setup
    custom_fields.create_definition(session, "project", "Site", "text")
    draft.message_type.templates[0].subject_template = "NOC {{ project.site }}!"
    assert sending.render(session, draft, "R").subject == "NOC !"


def test_fingerprint_detects_the_same_message(setup):
    _, draft = setup
    same = sending.Draft(**draft.__dict__)
    assert sending.fingerprint(draft) == sending.fingerprint(same)
    same.params = {"amount": "5"}
    assert sending.fingerprint(draft) != sending.fingerprint(same)


def test_preview_does_not_reserve_or_log(session, setup, tmp_path):
    _, draft = setup
    rendered, files = sending.preview(session, draft, tmp_path / "p")
    assert rendered.context["ref"] == "SRM/R18/001"
    assert files.docx_path.exists() and files.pdf_path.exists()
    assert refs.suggest_ref(session, draft.project) == "SRM/R18/001"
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
    assert sending.send(session, draft, allow_duplicate=True).status == "sent"


def test_invoices_with_different_amounts_are_not_duplicates(session, setup):
    _, draft = setup
    _invoice_type(session, draft)
    assert sending.send(session, draft).status == "sent"
    with pytest.raises(sending.DuplicateSendError):
        sending.send(session, draft)
    draft.params = {**draft.params, "amount": "99"}
    assert sending.send(session, draft).status == "sent"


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
    assert refs.suggest_ref(session, draft.project) == "SRM/R18/001"


def _invoice_type(session, draft):
    mt = draft.message_type
    mts.update_message_type(session, mt, mt.name, "", True)
    draft.params = {"amount": "1,250.50", "due_date": dt.date(2027, 1, 15)}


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
    assert refs.suggest_ref(session, draft.project) == "SRM/R18/001"


def test_non_invoice_types_create_no_invoice(session, setup):
    from secretary.db.models import Invoice

    _, draft = setup
    sending.send(session, draft)
    assert session.scalar(select(func.count()).select_from(Invoice)) == 0


def test_project_without_code_cannot_be_sent(session, setup):
    _, draft = setup
    draft.project.code = ""
    with pytest.raises(ValueError, match="needs a project code"):
        sending.send(session, draft)


def test_unofficial_letter_is_marked_and_hides_the_stamp(session, setup, tmp_path):
    _, draft = setup
    draft.official = False
    assert sending.render(session, draft, "R").context["official"] is False
    assert sending.send(session, draft).official is False
    draft.official = True
    assert sending.render(session, draft, "R").context["official"] is True


def test_official_and_unofficial_copies_are_not_duplicates(session, setup):
    _, draft = setup
    sending.send(session, draft)
    draft.official = False
    sending.send(session, draft)  # would raise DuplicateSendError otherwise


def test_invoice_params_are_stored_and_usable_in_the_text(session, setup):
    _, draft = setup
    _invoice_type(session, draft)
    for t in draft.message_type.templates:
        t.body_template = "Please pay {{ amount }} by {{ due_date }}."
    doc = sending.send(session, draft)
    assert doc.status == "sent"
    assert doc.params == {"amount": "1250.50", "due_date": "2027-01-15"}
    assert doc.body == "Please pay 1250.50 by 2027-01-15."


def test_invoice_without_due_date_is_allowed(session, setup):
    from secretary.db.models import Invoice

    _, draft = setup
    _invoice_type(session, draft)
    draft.params = {"amount": "10", "due_date": ""}
    assert sending.send(session, draft).status == "sent"
    assert session.scalars(select(Invoice)).one().due_date is None


def test_invoice_amount_is_required(session, setup):
    _, draft = setup
    _invoice_type(session, draft)
    draft.params = {}
    with pytest.raises(ValueError, match="Enter the invoice amount"):
        sending.send(session, draft)
    assert session.scalar(select(func.count()).select_from(Document)) == 0


def test_params_are_ignored_for_non_invoice_types(session, setup):
    _, draft = setup
    draft.params = {"amount": "oops"}
    assert sending.send(session, draft).params == {}


def test_amount_in_the_text_is_refused_for_non_invoice_types(session, setup):
    _, draft = setup
    draft.message_type.templates[0].body_template = "Pay {{ amount }}"
    with pytest.raises(ValueError, match="unknown placeholders: amount"):
        sending.render(session, draft, "R")


def test_html_letter_sends_without_word(session, setup, monkeypatch):
    handler, draft = setup
    monkeypatch.setattr(documents, "word_available", lambda: False)
    monkeypatch.setattr(documents, "html_pdf_available", lambda: True)

    def fake_html_pdf(html_path, pdf_path):
        Path(pdf_path).write_bytes(b"%PDF-1.4 fake")
        return Path(pdf_path)

    monkeypatch.setattr(documents, "html_to_pdf", fake_html_pdf)
    mts.store_letter_template(
        "en",
        b"<p>{{ ref }}</p><h1>{{ subject }}</h1><div>{{ body }}</div>",
        "html",
    )
    doc = sending.send(session, draft)
    assert doc.status == "sent"
    assert doc.docx_file.endswith(".html")
    html = archive.absolute(doc.docx_file).read_text(encoding="utf-8")
    assert doc.ref in html and "Dear Sam Carter" in html
    assert len(handler.envelopes) == 1


def test_html_letter_needs_the_pdf_engine(session, setup, monkeypatch):
    _, draft = setup
    monkeypatch.setattr(documents, "html_pdf_available", lambda: False)
    mts.store_letter_template("en", b"<div>{{ body }}</div>", "html")
    with pytest.raises(documents.RenderError, match="WeasyPrint"):
        sending.send(session, draft)


def test_broken_email_note_does_not_burn_a_ref(session, setup, tmp_path):
    handler, draft = setup
    (tmp_path / "data" / "cover_notes.json").write_text(
        '{"en": "Dear {{ contact.nam }}"}', encoding="utf-8"
    )
    with pytest.raises(documents.RenderError, match="nam"):
        sending.send(session, draft)
    assert session.scalar(select(func.count()).select_from(Document)) == 0
    assert handler.envelopes == []
    draft.send_email = False  # the PDF-only path does not use the note
    assert sending.send(session, draft).ref == "SRM/R18/001"
