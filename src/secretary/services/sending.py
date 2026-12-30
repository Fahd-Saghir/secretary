"""The send flow: validate, preview, create the letter, archive and log.

Order of work in `send`:
1. Cheap checks (settings, password, Word) that cost nothing.
2. Make the letter file and the PDF in a temporary folder, with the reference
   the letter would get. The database is not locked while Word works.
3. Only when both files exist, one short transaction reserves the number,
   copies the files into the archive and writes the letter's row (and its
   invoice). An error before the commit leaves no row, no archive file and an
   unused number. A marker file lets the next letter clean up after a crash
   between the copy and the commit.
4. For an email only: send the PDF and record the outcome (sent, partial,
   uncertain or failed). A failed email keeps its row and its number.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import html
import json
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from secretary.db.models import (
    Document,
    MessageTemplate,
    MessageType,
    Project,
    Recipient,
    _now,
)
from secretary.db.session import data_dir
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
from secretary.services.directory import valid_email
from secretary.services.settings import SmtpSettings, load_smtp

logger = logging.getLogger(__name__)


@dataclass
class Draft:
    """Everything the user chose on the send screen."""

    project: Project
    message_type: MessageType
    language: str
    date: dt.date
    # who the letter is addressed to; a letter may have none
    recipient: Recipient | None = None
    # addresses to email; empty for a PDF-only letter
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)  # invoice amount and due date, if any
    body: str | None = None  # text the user typed; None = use the message type text
    # the letter text edited with the page's editor (bold, sizes, lists...); it
    # replaces `body`. None = not edited.
    body_html: str | None = None
    official: bool = True  # False = the letter is made without the stamp
    # True = email the PDF; False = only make the PDF, archive it and log it
    send_email: bool = True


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
    recipient = draft.recipient
    if recipient is not None and recipient.archived:
        raise ValueError(f"The recipient '{recipient.name}' is archived.")
    if not draft.send_email:
        return
    if not draft.to:
        raise ValueError("Enter at least one email address.")
    for address in draft.to:
        if not valid_email(address):
            raise ValueError(f"To: '{address}' is not a valid email address.")


def _validate(session: Session, draft: Draft) -> MessageTemplate:
    project, mt = draft.project, draft.message_type
    if project.archived or mt.archived:
        raise ValueError("The project and message type must both be active.")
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
        draft.project,
        draft.recipient,
        draft.date,
        ref,
        "",
        "",
        params,
        draft.language,
        draft.official,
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
        draft.recipient.id if draft.recipient else None,
        draft.project.id,
        draft.message_type.id,
        draft.language,
        sorted(draft.to),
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

# The two email choices on Create a letter. A code switch, not a user setting.
EMAIL_CHOICES_ENABLED = False


def _emails(draft: Draft) -> list[str]:
    return list(dict.fromkeys(draft.to)) if draft.send_email else []


def _check_not_duplicate(session: Session, draft: Draft, rendered: Rendered) -> None:
    same_recipient = (
        Document.recipient_id == draft.recipient.id
        if draft.recipient
        else Document.recipient_id.is_(None)
    )
    recent = session.scalars(
        select(Document).where(
            same_recipient,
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


MAX_TRIES = 3
MARKER_NAME = "creating.json"


def send(session: Session, draft: Draft, allow_duplicate: bool = False) -> Document:
    """Create the letter: make its files, then give it a number, archive it and
    log it in one step. With `draft.send_email` also email the PDF.

    Raises ValueError (or MissingPasswordError) if the letter cannot be created;
    nothing is written then and the number stays free. Once the letter exists,
    an email that fails is recorded on the returned Document."""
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
    for _ in range(MAX_TRIES):
        try:
            made = _attempt(session, draft, settings, style, allow_duplicate)
        except ValueError:
            raise
        except Exception as e:
            logger.exception("The letter could not be created")
            raise ValueError(
                f"The letter could not be created ({type(e).__name__}): {e}"
            ) from e
        if made:
            break
    else:
        raise ValueError(
            "Other letters were being created at the same time. Try again."
        )
    doc, rendered = made
    if settings:
        _email(session, doc, rendered, settings)
    return doc


def _attempt(
    session: Session,
    draft: Draft,
    settings: SmtpSettings | None,
    style: letter_style.Style,
    allow_duplicate: bool,
) -> tuple[Document, Rendered] | None:
    """Make the files in a temporary folder, then record the letter. None means
    another tab took the number while the files were made: the number is printed
    in the letter, so the caller must start again."""
    # A file still held by Word must not turn a created letter into an error.
    with tempfile.TemporaryDirectory(
        prefix="secretary_letter_", ignore_cleanup_errors=True
    ) as tmp:
        ref = suggested_ref(session, draft)
        rendered = render(session, draft, ref)
        if settings:  # a broken email note must not stop the letter late
            cover.render_cover_note(draft.language, rendered.context)
        if not allow_duplicate:  # early, so nobody waits for Word first
            _check_not_duplicate(session, draft, rendered)
        files = documents.render_files(
            mts.letter_path(draft.language),
            rendered.context,
            Path(tmp),
            archive.safe_name(ref),
            style,
        )
        if files.pdf_path is None:
            raise documents.RenderError(files.pdf_error)
        doc = _record(session, draft, rendered, files, settings, ref, allow_duplicate)
    return (doc, rendered) if doc else None


def _marker_path() -> Path:
    return data_dir() / MARKER_NAME


def _write_marker(relative_paths: list[str]) -> None:
    with _marker_path().open("w", encoding="utf-8") as marker:
        json.dump(relative_paths, marker)
        marker.flush()
        os.fsync(marker.fileno())


def _remove_leftovers(session: Session) -> None:
    """Delete the files a crashed letter copied but never committed. Only files
    named in the marker and in no Document row are touched. Call it only while
    holding the database write lock, so the files cannot be another tab's."""
    marker = _marker_path()
    if not marker.exists():
        return
    try:
        listed = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        listed = []  # an unreadable marker lists nothing
    if not isinstance(listed, list):
        listed = []
    for relative in (p for p in listed if isinstance(p, str)):
        in_use = session.scalar(
            select(Document.id).where(
                (Document.docx_file == relative) | (Document.pdf_file == relative)
            )
        )
        if in_use is None:
            archive.absolute(relative).unlink(missing_ok=True)
    marker.unlink(missing_ok=True)


def _undo_copies(copied: list[Path]) -> None:
    """Remove this call's archive files, then the marker. If a file cannot be
    removed the marker stays, so the next letter tries again."""
    try:
        for path in copied:
            path.unlink(missing_ok=True)
        _marker_path().unlink(missing_ok=True)
    except OSError:
        logger.exception("Files of a failed letter could not be removed")


def _record(
    session: Session,
    draft: Draft,
    rendered: Rendered,
    files: documents.RenderedFiles,
    settings: SmtpSettings | None,
    ref: str,
    allow_duplicate: bool,
) -> Document | None:
    """The only place that writes a letter: one short transaction that reserves
    the number, copies the files into the archive and writes the row. Returns
    None, having written nothing, if the number is no longer the one in `ref`."""
    copied: list[Path] = []
    try:
        if refs.reserve_ref(session, draft.project) != ref:
            session.rollback()
            return None
        _remove_leftovers(session)
        if not allow_duplicate:  # another tab may have finished the same letter
            _check_not_duplicate(session, draft, rendered)
        docx_file, pdf_file = archive.relative_paths(
            draft.project.name, draft.date, ref, files.docx_path.suffix.lstrip(".")
        )
        targets = [archive.absolute(docx_file), archive.absolute(pdf_file)]
        for relative, target in zip((docx_file, pdf_file), targets, strict=True):
            if target.exists():
                raise documents.RenderError(
                    f"Archive files for {ref} already exist ({relative}); nothing "
                    "was overwritten. Move or rename them, then create the letter "
                    "again."
                )
        doc = _new_document(draft, rendered, settings, ref, docx_file, pdf_file)
        session.add(doc)
        try:
            session.flush()
        except IntegrityError:  # a project, recipient or subject is gone
            raise ValueError(
                "The project, recipient or subject was deleted in the meantime. "
                "Reload the page and try again."
            ) from None
        if settings is None:  # PDF only: the letter is complete
            invoices.create_for_document(session, doc)
        _write_marker([docx_file, pdf_file])
        sources = [files.docx_path, files.pdf_path]
        for source, target in zip(sources, targets, strict=True):
            target.parent.mkdir(parents=True, exist_ok=True)
            copied.append(target)  # before the copy: a half-written file counts
            shutil.copyfile(source, target)
        session.commit()
    except Exception:
        if copied:  # else the marker may belong to an earlier crash: keep it
            _undo_copies(copied)  # while the write lock is still held
        session.rollback()
        raise
    except BaseException:  # the program is being stopped: the marker stays
        session.rollback()
        raise
    with contextlib.suppress(OSError):  # the next letter handles a stale marker
        _marker_path().unlink()
    return doc


def _new_document(
    draft: Draft,
    rendered: Rendered,
    settings: SmtpSettings | None,
    ref: str,
    docx_file: str,
    pdf_file: str,
) -> Document:
    return Document(
        ref=ref,
        message_type_id=draft.message_type.id,
        client_name=draft.project.client_name,
        project_id=draft.project.id,
        recipient_id=draft.recipient.id if draft.recipient else None,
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
        status="pending" if settings else "generated",
        docx_file=docx_file,
        pdf_file=pdf_file,
    )


def _email(
    session: Session, doc: Document, rendered: Rendered, settings: SmtpSettings
) -> None:
    """Email the PDF of a letter that exists and record what happened. The row
    was committed as pending before this started, so a crash leaves it complete."""
    try:
        rtl = doc.language in mts.RTL_LANGUAGES
        note = cover.render_cover_note(doc.language, rendered.context)
        pdf_path = archive.absolute(doc.pdf_file)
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
            joinedload(Document.project),
            joinedload(Document.recipient),
        )
        .order_by(Document.created_at.desc(), Document.id.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(Document.status == status)
    return list(session.scalars(stmt))
