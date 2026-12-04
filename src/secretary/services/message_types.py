"""Message types: what can be sent, in which languages, with which fields."""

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
    Client,
    Contact,
    CustomFieldDef,
    MessageTemplate,
    MessageType,
    Project,
)
from secretary.db.session import data_dir
from secretary.services import custom_fields, documents, refs
from secretary.services.directory import find_duplicate, valid_email

CATEGORIES = {
    "invoice": "Invoice",
    "noc": "NOC",
    "payment_request": "Payment request",
    "other": "Other",
}
BODY_MODES = {
    "fixed": "Fixed text (not editable when sending)",
    "editable": "Default text, editable when sending",
    "free": "Free text typed each time",
}
LANGUAGES = {"en": "English", "ar": "Arabic"}
RTL_LANGUAGES = frozenset({"ar"})
SCOPE = "message_type"
NAME_MAX = 200
MAX_TEMPLATE_BYTES = 10 * 1024 * 1024


def templates_root() -> Path:
    return data_dir() / "templates"


def template_path(template: MessageTemplate) -> Path | None:
    return templates_root() / template.template_file if template.template_file else None


# ---- message types ----------------------------------------------------------


def _check_cc(default_cc: str) -> str:
    addresses = [
        a.strip() for a in default_cc.replace(";", ",").split(",") if a.strip()
    ]
    for address in addresses:
        if not valid_email(address):
            raise ValueError(f"'{address}' is not a valid email address.")
    return ", ".join(addresses)


def _check_basics(session, name, category, body_mode, exclude_id=None) -> str:
    name = (name or "").strip()
    if not name:
        raise ValueError("Name is required.")
    if len(name) > NAME_MAX:
        raise ValueError(f"Name must be at most {NAME_MAX} characters.")
    if category not in CATEGORIES:
        raise ValueError("Unknown category.")
    if body_mode not in BODY_MODES:
        raise ValueError("Unknown body mode.")
    if find_duplicate(session, MessageType.name, name, exclude_id=exclude_id):
        raise ValueError(
            f"A message type named '{name}' already exists (it may be archived)."
        )
    return name


def create_message_type(
    session: Session,
    name: str,
    category: str,
    body_mode: str,
    primary_language: str,
    secondary_language: str = "",
) -> MessageType:
    name = _check_basics(session, name, category, body_mode)
    if primary_language not in LANGUAGES:
        raise ValueError("Choose a primary language.")
    if secondary_language and secondary_language not in LANGUAGES:
        raise ValueError("Unknown second language.")
    if secondary_language == primary_language:
        raise ValueError("The second language must differ from the first.")
    mt = MessageType(name=name, category=category, body_mode=body_mode)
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
    category: str,
    body_mode: str,
    default_cc: str,
) -> MessageType:
    name = _check_basics(session, name, category, body_mode, mt.id)
    default_cc = _check_cc(default_cc)  # validate everything before changing anything
    mt.name = name
    mt.category = category
    mt.body_mode = body_mode
    mt.default_cc = default_cc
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


# ---- languages and templates ------------------------------------------------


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


def store_template_file(
    session: Session, template: MessageTemplate, content: bytes
) -> set[str]:
    """Save an uploaded .docx for this language. Returns the placeholder names
    the file uses so the caller can warn about unknown ones."""
    if len(content) > MAX_TEMPLATE_BYTES:
        raise ValueError("That file is too large (the limit is 10 MB).")
    try:
        Document(io.BytesIO(content))  # parses the file; fails if not a real .docx
    except Exception:  # noqa: BLE001 - python-docx raises several error types
        raise ValueError("That file is not a valid Word (.docx) document.") from None
    relative = f"{template.message_type_id}/{template.language}.docx"
    target = templates_root() / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    # Check the new file under a temporary name, so a bad upload can never
    # damage the template that already works.
    handle, staged_name = tempfile.mkstemp(dir=target.parent, suffix=".new")
    staged = Path(staged_name)
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(content)
        variables = documents.docx_variables(staged)
        template.template_file = relative
        session.flush()
        try:
            os.replace(staged, target)
        except OSError:  # e.g. the file is open in Word or locked by antivirus
            raise ValueError(
                "The template file is in use. Close it in Word and try again."
            ) from None
    finally:
        staged.unlink(missing_ok=True)
    return variables


def set_ref_format(
    session: Session, mt: MessageType, ref_format: str, scope: str
) -> None:
    ref_format = refs.validate_format(ref_format, scope)
    if ref_format:
        clash = session.scalar(
            select(MessageType).where(
                MessageType.ref_format == ref_format, MessageType.id != mt.id
            )
        )
        if clash:
            raise ValueError(
                f"'{clash.name}' already uses this format, so their reference "
                "numbers would clash. Add {type} to tell them apart."
            )
    mt.ref_format = ref_format
    mt.ref_scope = scope
    session.flush()


# ---- fields and invoice tracking -------------------------------------------


def list_fields(session: Session, mt: MessageType) -> list[CustomFieldDef]:
    return custom_fields.list_definitions(session, SCOPE, mt.id)


def add_field(session: Session, mt: MessageType, label: str, field_type: str, **kw):
    return custom_fields.create_definition(
        session, SCOPE, label, field_type, owner_id=mt.id, **kw
    )


def delete_field(session: Session, mt: MessageType, definition: CustomFieldDef):
    if definition.key in (mt.amount_field_key, mt.due_date_field_key):
        raise ValueError(
            "This field is used for invoice tracking. Change the tracking setup first."
        )
    custom_fields.delete_definition(session, definition)


def set_invoice_tracking(
    session: Session,
    mt: MessageType,
    enabled: bool,
    amount_key: str = "",
    due_date_key: str = "",
) -> None:
    if not enabled:
        mt.tracked_as_invoice = False
        mt.amount_field_key = mt.due_date_field_key = ""
        session.flush()
        return
    fields = {f.key: f for f in list_fields(session, mt)}
    if amount_key not in fields or fields[amount_key].field_type != "number":
        raise ValueError("Choose a Number field as the invoice amount.")
    if due_date_key and (
        due_date_key not in fields or fields[due_date_key].field_type != "date"
    ):
        raise ValueError("The due date must be a Date field.")
    mt.tracked_as_invoice = True
    mt.amount_field_key = amount_key
    mt.due_date_field_key = due_date_key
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
    """Render one language with fake data so the admin can check a template.
    Raises RenderError for template problems; a PDF failure is reported in
    the result instead, so the Word output is still available."""
    path = template_path(template)
    if path is None or not path.exists():
        raise documents.RenderError("Upload a Word template for this language first.")
    params = {f.key: documents.sample_value(f) for f in list_fields(session, mt)}
    project_values = {
        f.key: documents.sample_value(f)
        for f in custom_fields.list_definitions(session, "project")
    }
    context = documents.build_context(
        Client(name="Sample Client Co.", abbreviation="SAMPLE"),
        Project(
            name="Sample Project", code="SP-01", notes="", custom_values=project_values
        ),
        [Contact(name="Sam Carter", email="sam@example.com", role="Project Engineer")],
        dt.date.today(),
        "SAMPLE-0001",
        "",
        "",
        params,
    )
    context["subject"] = documents.render_subject(template.subject_template, context)
    context["body"] = documents.render_text(template.body_template, context)
    files = documents.render_files(path, context, out_dir, "test")
    return SampleRender(context["subject"], context["body"], files)


# ---- checks -----------------------------------------------------------------


def allowed_placeholders(session: Session, mt: MessageType) -> set[str]:
    return set(custom_fields.RESERVED_KEYS) | {f.key for f in list_fields(session, mt)}


def check_template(
    session: Session, mt: MessageType, template: MessageTemplate
) -> list[str]:
    """Problems that would stop one language of a message type from being sent."""
    problems: list[str] = []
    allowed = allowed_placeholders(session, mt)
    lang = LANGUAGES.get(template.language, template.language)
    path = template_path(template)
    if path is None or not path.exists():
        problems.append(f"{lang}: no Word template uploaded.")
    else:
        try:
            unknown = documents.docx_variables(path) - allowed
        except documents.RenderError as e:
            problems.append(f"{lang}: {e}")
        else:
            if unknown:
                problems.append(
                    f"{lang}: the Word file uses unknown placeholders: "
                    + ", ".join(sorted(unknown))
                )
    if not template.subject_template.strip():
        problems.append(f"{lang}: the email subject is empty.")
    if not template.body_template.strip() and mt.body_mode != "free":
        problems.append(f"{lang}: the email body text is empty.")
    for label, text in (
        ("subject", template.subject_template),
        ("body", template.body_template),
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


def check_message_type(session: Session, mt: MessageType) -> list[str]:
    """Problems with any language of this message type. Empty = all ready."""
    return [p for t in mt.templates for p in check_template(session, mt, t)]


def ready_languages(session: Session, mt: MessageType) -> list[str]:
    """Languages that can be sent today (one working language is enough)."""
    return [t.language for t in mt.templates if not check_template(session, mt, t)]
