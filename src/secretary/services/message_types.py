"""Message types: fixed letters (subject and text per language) that share one
Word letter template per language."""

from __future__ import annotations

import datetime as dt
import io
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from secretary.db.models import (
    Authority,
    Client,
    Contact,
    MessageTemplate,
    MessageType,
    Project,
)
from secretary.db.session import data_dir
from secretary.services import custom_fields, documents
from secretary.services.directory import find_duplicate, valid_email

LANGUAGES = {"en": "English", "ar": "Arabic"}
RTL_LANGUAGES = frozenset({"ar"})
NAME_MAX = 200
MAX_TEMPLATE_BYTES = 10 * 1024 * 1024
# Inputs that only invoice-type messages have; usable in their subject and text.
INVOICE_KEYS = frozenset({"amount", "due_date"})
# What a subject, text or letter template can use, with a short description.
PLACEHOLDERS = [
    ("ref", "Reference number"),
    ("date", "Date as 04/12/2026"),
    ("date_long", "Date as 4 December 2026"),
    ("client.name", "Client name"),
    ("client.address", "Client address (several lines)"),
    ("project.name", "Project name"),
    ("project.code", "Project code"),
    ("authority.name", "Authority name"),
    ("authority.address", "Authority address (several lines)"),
    ("contact.title", "First chosen contact's title"),
    ("contact.name", "First chosen contact's name (may be empty)"),
    ("contact.email", "First chosen contact's email (may be empty)"),
    (
        "contacts",
        "All chosen contacts, e.g. `{% for c in contacts %}{{ c.title }}{% endfor %}`",
    ),
    ("recipient", "Ready-made recipient block: title – name, authority, address"),
]


def templates_root() -> Path:
    return data_dir() / "templates"


# ---- the shared letter templates -------------------------------------------------


def letter_path(language: str) -> Path:
    """The letter template in use for this language: an HTML file if one was
    uploaded, otherwise the Word file (which may not exist yet)."""
    root = templates_root()
    for suffix in (".html", ".docx"):
        path = root / f"letter_{language}{suffix}"
        if path.exists():
            return path
    return root / f"letter_{language}.docx"


def letter_variables(path: Path) -> set[str]:
    if documents.is_html(path):
        try:
            return documents.html_variables(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError) as e:
            raise documents.RenderError(f"The HTML file could not be read: {e}") from e
    return documents.docx_variables(path)


def letter_problems(language: str) -> list[str]:
    """Why the letter template of this language cannot be used (empty = fine)."""
    name = LANGUAGES.get(language, language)
    path = letter_path(language)
    if not path.exists():
        return [f"{name}: no letter template uploaded (see Settings)."]
    try:
        used = letter_variables(path)
    except documents.RenderError as e:
        return [f"{name} letter template: {e}"]
    unknown = used - custom_fields.RESERVED_KEYS - INVOICE_KEYS
    problems = []
    if unknown:
        problems.append(
            f"{name} letter template uses unknown placeholders: "
            + ", ".join(sorted(unknown))
        )
    if "body" not in used:
        problems.append(f"{name} letter template has no {{{{ body }}}} placeholder.")
    return problems


def has_stamp_switch(language: str) -> bool:
    """True when the letter template uses {{ official }}, so the Official /
    Unofficial choice can hide the stamp. Without it the stamp is always shown."""
    path = letter_path(language)
    if not path.exists():
        return True  # nothing to warn about yet
    try:
        return "official" in letter_variables(path)
    except documents.RenderError:
        return True  # reported elsewhere


def store_letter_template(
    language: str, content: bytes, kind: str = "docx"
) -> set[str]:
    """Save an uploaded .docx or .html as the letter template of this language
    (replacing the other kind). Returns the placeholder names it uses so the
    caller can warn about unknown ones. A bad upload never damages the template
    that already works."""
    if language not in LANGUAGES:
        raise ValueError("Unknown language.")
    if kind not in ("docx", "html"):
        raise ValueError("The letter must be a .docx or .html file.")
    if len(content) > MAX_TEMPLATE_BYTES:
        raise ValueError("That file is too large (the limit is 10 MB).")
    if kind == "docx":
        try:
            Document(io.BytesIO(content))  # fails if not a real .docx
        except Exception:  # noqa: BLE001 - python-docx raises several error types
            raise ValueError(
                "That file is not a valid Word (.docx) document."
            ) from None
    else:
        try:
            content.decode("utf-8")
        except UnicodeError:
            raise ValueError("The HTML file must be saved as UTF-8.") from None
    target = templates_root() / f"letter_{language}.{kind}"
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, staged_name = tempfile.mkstemp(dir=target.parent, suffix=".new")
    staged = Path(staged_name)
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(content)
        if kind == "html":  # rejects broken placeholders
            variables = documents.html_variables(content.decode("utf-8"))
        else:
            variables = documents.docx_variables(staged)
        try:
            os.replace(staged, target)
        except OSError:  # e.g. the file is open in Word or locked by antivirus
            raise ValueError(
                "The template file is in use. Close it in Word and try again."
            ) from None
        other = (
            templates_root()
            / f"letter_{language}.{'docx' if kind == 'html' else 'html'}"
        )
        other.unlink(missing_ok=True)  # one letter per language, never two
    finally:
        staged.unlink(missing_ok=True)
    return variables


# ---- message types -------------------------------------------------------------


def _check_cc(default_cc: str) -> str:
    addresses = [
        a.strip() for a in default_cc.replace(";", ",").split(",") if a.strip()
    ]
    for address in addresses:
        if not valid_email(address):
            raise ValueError(f"'{address}' is not a valid email address.")
    return ", ".join(addresses)


def _check_name(session, name, exclude_id=None) -> str:
    name = (name or "").strip()
    if not name:
        raise ValueError("Name is required.")
    if len(name) > NAME_MAX:
        raise ValueError(f"Name must be at most {NAME_MAX} characters.")
    if find_duplicate(session, MessageType.name, name, exclude_id=exclude_id):
        raise ValueError(
            f"A message type named '{name}' already exists (it may be archived)."
        )
    return name


def create_message_type(
    session: Session,
    name: str,
    primary_language: str,
    secondary_language: str = "",
    tracked_as_invoice: bool = False,
) -> MessageType:
    name = _check_name(session, name)
    if primary_language not in LANGUAGES:
        raise ValueError("Choose a primary language.")
    if secondary_language and secondary_language not in LANGUAGES:
        raise ValueError("Unknown second language.")
    if secondary_language == primary_language:
        raise ValueError("The second language must differ from the first.")
    mt = MessageType(name=name, tracked_as_invoice=tracked_as_invoice)
    mt.templates.append(MessageTemplate(language=primary_language, is_primary=True))
    if secondary_language:
        mt.templates.append(MessageTemplate(language=secondary_language))
    session.add(mt)
    session.flush()
    return mt


def update_message_type(
    session: Session,
    mt: MessageType,
    name: str,
    default_cc: str,
    tracked_as_invoice: bool,
) -> MessageType:
    name = _check_name(session, name, mt.id)
    default_cc = _check_cc(default_cc)  # validate everything before changing anything
    mt.name = name
    mt.default_cc = default_cc
    mt.tracked_as_invoice = tracked_as_invoice
    session.flush()
    return mt


def list_message_types(session: Session, include_archived: bool = False):
    stmt = select(MessageType).order_by(func.lower(MessageType.name))
    if not include_archived:
        stmt = stmt.where(MessageType.archived.is_(False))
    return list(session.scalars(stmt))


def set_archived(session: Session, mt: MessageType, flag: bool) -> None:
    mt.archived = flag
    session.flush()


def default_cc_list(mt: MessageType) -> list[str]:
    return [a.strip() for a in mt.default_cc.split(",") if a.strip()]


# ---- languages and texts -------------------------------------------------------


def add_secondary_language(session: Session, mt: MessageType, language: str):
    if len(mt.templates) >= 2:
        raise ValueError("A message type has at most two languages.")
    if language not in LANGUAGES or any(t.language == language for t in mt.templates):
        raise ValueError("Choose a language this message type does not have yet.")
    template = MessageTemplate(language=language)
    mt.templates.append(template)
    session.flush()
    return template


def update_template_texts(
    session: Session, template: MessageTemplate, subject: str, body: str
) -> None:
    # Fail early on bad placeholder syntax.
    documents.text_variables(subject)
    documents.text_variables(body)
    template.subject_template = subject
    template.body_template = body
    session.flush()


# ---- test render ------------------------------------------------------------


@dataclass
class SampleRender:
    subject: str
    body: str
    files: documents.RenderedFiles


def render_sample(
    session: Session, mt: MessageType, template: MessageTemplate, out_dir: Path
) -> SampleRender:
    """Render one language with fake data so the admin can check the letter.
    Raises RenderError for template problems; a PDF failure is reported in
    the result instead, so the Word output is still available."""
    path = letter_path(template.language)
    if not path.exists():
        raise documents.RenderError("Upload a letter template for this language first.")
    params = (
        {"amount": "1000", "due_date": dt.date.today().isoformat()}
        if mt.tracked_as_invoice
        else {}
    )
    project_values = {
        f.key: documents.sample_value(f)
        for f in custom_fields.list_definitions(session, "project")
    }
    context = documents.build_context(
        Client(name="Sample Client Co.", abbreviation="SAMPLE", address="Sample City"),
        Project(
            name="Sample Project", code="SP-01", notes="", custom_values=project_values
        ),
        [Contact(title="Plan Drawer", name="Sam Carter", email="sam@example.com")],
        dt.date.today(),
        "SAMPLE-0001",
        "",
        "",
        params,
        template.language,
        authority=Authority(name="Sample Authority", address="PO Box 1\nSample City"),
    )
    context["subject"] = documents.render_subject(template.subject_template, context)
    context["body"] = documents.render_text(template.body_template, context)
    files = documents.render_files(path, context, out_dir, "test")
    return SampleRender(context["subject"], context["body"], files)


# ---- checks -----------------------------------------------------------------


def allowed_placeholders(mt: MessageType) -> set[str]:
    """Names usable in the subject and text of this message type."""
    names = set(custom_fields.RESERVED_KEYS)
    return names | INVOICE_KEYS if mt.tracked_as_invoice else names


def check_template(mt: MessageType, template: MessageTemplate) -> list[str]:
    """Problems that would stop one language of a message type from being sent."""
    lang = LANGUAGES.get(template.language, template.language)
    problems = letter_problems(template.language)
    if not template.subject_template.strip():
        problems.append(f"{lang}: the subject is empty.")
    if not template.body_template.strip():
        problems.append(f"{lang}: the text is empty.")
    allowed = allowed_placeholders(mt)
    for label, text in (
        ("subject", template.subject_template),
        ("text", template.body_template),
    ):
        try:
            unknown = documents.text_variables(text) - allowed
        except documents.RenderError as e:
            problems.append(f"{lang} {label}: {e}")
        else:
            if unknown:
                problems.append(
                    f"{lang} {label} uses unknown placeholders: "
                    + ", ".join(sorted(unknown))
                )
    return problems


def check_message_type(mt: MessageType) -> list[str]:
    """Problems with any language of this message type. Empty = all ready."""
    return [p for t in mt.templates for p in check_template(mt, t)]


def ready_languages(mt: MessageType) -> list[str]:
    """Languages that can be sent today (one working language is enough)."""
    return [t.language for t in mt.templates if not check_template(mt, t)]
