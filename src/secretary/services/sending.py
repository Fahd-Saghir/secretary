"""The send flow: validate, preview, send, archive and log.

Order of work in `send`:
1. Cheap checks that cost nothing (settings, password, Word, a dry-run render),
   so a mistake never uses up a reference number.
2. Reserve the ref and write the Document row (status "pending"), then commit.
   From here on the ref is on record, whatever happens next.
3. Render the Word file and PDF into the archive, email the PDF, and record
   the outcome: sent, partial (some recipients refused) or failed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from secretary.db.models import (
    Authority,
    Client,
    Contact,
    Document,
    MessageTemplate,
    MessageType,
    Project,
    _now,
)
from secretary.services import (
    archive,
    cover,
    custom_fields,
    documents,
    invoices,
    letter_style,
    refs,
    rich_text,
    smtp,
)
from secretary.services import message_types as mts
from secretary.services.directory import contact_label, valid_email
from secretary.services.settings import SmtpSettings, load_smtp


@dataclass
class Draft:
    """Everything the user chose on the send screen."""

    project: Project
    message_type: MessageType
    language: str
    contacts: list[Contact]
    date: dt.date
    cc: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)  # invoice amount and due date, if any
    body: str | None = None  # text the user typed; None = use the message type text
    # the letter text edited with the page's editor (bold, sizes, lists...); it
    # replaces `body`. None = not edited.
    body_html: str | None = None
    official: bool = True  # False = the letter is made without the stamp
    client: Client | None = None  # optional: only fills the letter's client fields
    # True = email the PDF; False = only make the PDF, archive it and log it
    send_email: bool = True
    # who the letter is addressed to; `contacts` must belong to this authority.
    # A PDF-only letter may have neither.
    authority: Authority | None = None


@dataclass
class Rendered:
    template: MessageTemplate
    params: dict
    context: dict
    subject: str
    body: str
    body_html: str = ""  # clean HTML of an edited body; empty = plain text only


def _template_for(draft: Draft) -> MessageTemplate:
    return next(
        (t for t in draft.message_type.templates if t.language == draft.language),
        None,
    )


def _check_recipients(draft: Draft) -> None:
    authority = draft.authority
    if authority is None:
        if draft.contacts:
            raise ValueError("Choose an authority first.")
    elif authority.archived:
        raise ValueError(f"The authority '{authority.name}' is archived.")
    if draft.send_email and not draft.contacts:
        raise ValueError("Choose at least one contact.")
    for contact in draft.contacts:
        label = contact_label(contact)
        if contact.authority_id != authority.id:
            raise ValueError(f"{label} is not a contact of {authority.name}.")
        if contact.archived:
            raise ValueError(f"{label} is archived.")
        if draft.send_email and not contact.email:
            raise ValueError(
                f"{label} has no email address. Add one under Clients, projects "
                "and authorities > Authorities, or remove this contact."
            )


def _validate(session: Session, draft: Draft) -> MessageTemplate:
    client, project, mt = draft.client, draft.project, draft.message_type
    if (client and client.archived) or project.archived or mt.archived:
        raise ValueError("The client, project and message type must all be active.")
    _check_recipients(draft)
    for address in draft.cc if draft.send_email else []:
        if not valid_email(address):
            raise ValueError(f"CC: '{address}' is not a valid email address.")
    template = _template_for(draft)
    if template is None:
        raise ValueError(f"'{mt.name}' has no {draft.language} version.")
    problems = mts.check_template(mt, template)
    if problems:
        raise ValueError("This message type is not ready:\n" + "\n".join(problems))
    return template


def render(session: Session, draft: Draft, ref: str) -> Rendered:
    """Validate the draft and produce the final subject and body. Raises
    ValueError (RenderError is one) with a message fit to show the user."""
    template = _validate(session, draft)
    mt = draft.message_type
    params = invoices.parse_params(mt, draft.params, draft.date)
    context = documents.build_context(
        draft.client,
        draft.project,
        draft.contacts,
        draft.date,
        ref,
        "",
        "",
        params,
        draft.language,
        draft.official,
        draft.authority,
    )
    # Project fields added after this project was created have no value yet.
    for definition in custom_fields.list_definitions(session, "project"):
        context["project"].setdefault(definition.key, "")

    subject = documents.render_subject(template.subject_template, context)
    if not subject:
        raise ValueError("The email subject is empty.")
    context["subject"] = subject

    body_html = ""
    if draft.body_html is not None:
        body_html = rich_text.clean_html(draft.body_html)
        body = rich_text.to_text(body_html)
    elif draft.body is None:
        body = documents.render_text(template.body_template, context).strip()
    else:
        body = draft.body.strip()
    if not body:
        raise ValueError("The letter text is empty.")
    context["body"] = body
    context["body_html"] = body_html  # the letter uses it when it is not empty
    return Rendered(template, params, context, subject, body, body_html)


def suggested_ref(session: Session, draft: Draft) -> str:
    """The ref the draft would get now (nothing is reserved). Raises ValueError
    if the project has no usable project code."""
    return refs.suggest_ref(session, draft.project)


def preview(
    session: Session, draft: Draft, out_dir: Path
) -> tuple[Rendered, documents.RenderedFiles]:
    """Render with the suggested ref, without reserving it or sending anything."""
    rendered = render(session, draft, suggested_ref(session, draft))
    files = documents.render_files(
        mts.letter_path(draft.language),
        rendered.context,
        out_dir,
        "preview",
        letter_style.load_style(session, draft.language),
    )
    return rendered, files


def fingerprint(draft: Draft) -> str:
    """Identifies "the same message", so the screen can warn about a double send."""
    key = [
        draft.client.id if draft.client else None,
        draft.authority.id if draft.authority else None,
        draft.project.id,
        draft.message_type.id,
        draft.language,
        sorted(c.id for c in draft.contacts),
        sorted(draft.cc),
        draft.date.isoformat(),
        {k: str(v) for k, v in draft.params.items()},
        draft.body,
        draft.body_html,
        draft.official,
    ]
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


STATUS_LABELS = {
    "sent": "Sent",
    "generated": "PDF only (not emailed)",
    "partial": "Partly sent",
    "uncertain": "Unknown (check BCC)",
    "failed": "Failed",
    "pending": "Interrupted",
}


class DuplicateSendError(ValueError):
    """An identical message was sent (or is being sent) a moment ago."""


DUPLICATE_WINDOW = dt.timedelta(minutes=5)


def _emails(draft: Draft) -> list[str]:
    return list(dict.fromkeys(c.email for c in draft.contacts if c.email))


def _check_not_duplicate(session: Session, draft: Draft, rendered: Rendered) -> None:
    same_client = (
        Document.client_id == draft.client.id
        if draft.client
        else Document.client_id.is_(None)
    )
    same_authority = (
        Document.authority_id == draft.authority.id
        if draft.authority
        else Document.authority_id.is_(None)
    )
    recent = session.scalars(
        select(Document).where(
            same_client,
            same_authority,
            Document.project_id == draft.project.id,
            Document.message_type_id == draft.message_type.id,
            Document.status != "failed",
            Document.created_at > _now() - DUPLICATE_WINDOW,
        )
    )
    to = sorted(_emails(draft))
    for doc in recent:
        if (
            sorted(doc.to_addresses) == to
            and doc.params == rendered.params
            and doc.official == draft.official
        ):
            raise DuplicateSendError(
                f"An identical message was already sent a moment ago "
                f"(reference {doc.ref}, {doc.status}). Check the Send log."
            )


def send(session: Session, draft: Draft, allow_duplicate: bool = False) -> Document:
    """Send the message, or with `draft.send_email` False only make, archive and
    log the PDF. Raises ValueError (or MissingPasswordError) if it cannot even be
    attempted; nothing is recorded then. Once a ref is reserved, every outcome,
    including failure, is recorded on the returned Document."""
    settings = None
    if draft.send_email:
        settings = load_smtp(session)
        settings.validate()
        if not smtp.get_password(settings.login):
            raise smtp.MissingPasswordError(smtp.credential_hint(settings.login))
    letter = mts.letter_path(draft.language)
    if not documents.pdf_engine_available(letter):
        raise documents.RenderError(documents.pdf_engine_missing_message(letter))
    style = letter_style.load_style(session, draft.language)
    # Dry run, including the letter fill: problems found now cost no ref number.
    trial = render(session, draft, suggested_ref(session, draft))
    with tempfile.TemporaryDirectory(prefix="secretary_dry_") as tmp:
        documents.render_source(
            letter, trial.context, Path(tmp) / ("dry" + letter.suffix), style
        )
    if draft.send_email:  # a broken email note must not cost a reference number
        cover.render_cover_note(draft.language, trial.context)
    if not allow_duplicate:
        _check_not_duplicate(session, draft, trial)

    try:
        ref = refs.reserve_ref(session, draft.project)
        rendered = render(session, draft, ref)  # same inputs, so this cannot differ
    except BaseException:
        session.rollback()  # never leave a reserved number half-applied
        raise
    docx_file, pdf_file = archive.relative_paths(
        draft.client.name if draft.client else None,
        draft.project.name,
        draft.date,
        ref,
        letter.suffix.lstrip("."),
    )
    doc = Document(
        ref=ref,
        message_type_id=draft.message_type.id,
        client_id=draft.client.id if draft.client else None,
        project_id=draft.project.id,
        authority_id=draft.authority.id if draft.authority else None,
        contacts=list(draft.contacts),
        language=draft.language,
        doc_date=draft.date,
        params=rendered.params,
        subject=rendered.subject,
        body=rendered.body,
        body_html=rendered.body_html or None,
        to_addresses=_emails(draft),
        cc_addresses=list(draft.cc) if draft.send_email else [],
        bcc_address=settings.bcc_address if settings else "",
        official=draft.official,
        docx_file=docx_file,
        pdf_file=pdf_file,
    )
    session.add(doc)
    # Ref and full content are on record before any slow step, so a crash from
    # here on leaves a complete "interrupted" row rather than an empty one.
    try:
        session.commit()
    except IntegrityError:  # another message type already produced this ref
        session.rollback()
        raise ValueError(
            f"The reference {ref} already exists. Change the reference format "
            "of this project so it cannot repeat."
        ) from None

    _deliver(session, doc, rendered, settings, style)
    return doc


def _deliver(
    session: Session,
    doc: Document,
    rendered: Rendered,
    settings: SmtpSettings | None,
    style: letter_style.Style,
) -> None:
    try:
        docx_path = archive.absolute(doc.docx_file)
        pdf_path = archive.absolute(doc.pdf_file)
        if docx_path.exists() or pdf_path.exists():
            raise documents.RenderError(
                f"Archive files for {doc.ref} already exist; nothing was overwritten."
            )
        files = documents.render_files(
            mts.letter_path(doc.language),
            rendered.context,
            docx_path.parent,
            docx_path.stem,
            style,
        )
        if files.pdf_path is None:
            raise documents.RenderError(files.pdf_error)
        if settings is None:  # PDF only: kept in the archive, nothing is emailed
            doc.status = "generated"
            invoices.create_for_document(session, doc)
            session.commit()
            return

        rtl = doc.language in mts.RTL_LANGUAGES
        note = cover.render_cover_note(doc.language, rendered.context)
        message = smtp.build_message(
            settings,
            to=doc.to_addresses,
            cc=doc.cc_addresses,
            subject=doc.subject,
            body=note,
            html=html.escape(note).replace("\n", "<br>") if rtl else None,
            rtl=rtl,
            pdf=(pdf_path.name, pdf_path.read_bytes()),
        )
        smtp.send_message(settings, message)
        doc.status, doc.sent_at = "sent", _now()
    except smtp.SmtpSendError as e:  # delivered to some recipients only
        doc.status, doc.error, doc.sent_at = "partial", str(e), _now()
    except smtp.SmtpUncertainError as e:  # may or may not have been delivered
        doc.status, doc.error = "uncertain", str(e)
    except (ValueError, smtp.MissingPasswordError) as e:
        doc.status, doc.error = "failed", str(e)
    except Exception as e:  # noqa: BLE001 - the outcome must always be recorded
        session.rollback()  # the row and its content were committed earlier
        doc.status, doc.error = "failed", f"Sending failed ({type(e).__name__}): {e}"
    if doc.status != "failed":  # it was issued, so it is a real invoice
        invoices.create_for_document(session, doc)
    session.commit()


def recent_documents(
    session: Session, status: str = "", limit: int = 200
) -> list[Document]:
    """Newest first, with the related names loaded in one query."""
    stmt = (
        select(Document)
        .options(
            joinedload(Document.message_type),
            joinedload(Document.client),
            joinedload(Document.project),
            joinedload(Document.authority),
            selectinload(Document.contacts),
        )
        .order_by(Document.created_at.desc(), Document.id.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(Document.status == status)
    return list(session.scalars(stmt))
