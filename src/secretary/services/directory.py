"""Projects and recipients: create, edit, list, archive.

Records that were ever sent to can only be archived; unused ones can be deleted.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from secretary.db.models import Contact, Document, Project, Recipient, document_contact
from secretary.services import custom_fields
from secretary.services.variables import PROJECT_ROLES

# No commas, semicolons, brackets or quotes: they would split an address list.
_PART = r"[^@\s,;<>()\[\]\"]+"
_EMAIL_RE = re.compile(rf"^{_PART}@{_PART}\.{_PART}$")
PROJECT_STATUSES = ("active", "closed")

# Arabic tatweel and vowel marks: they do not change which word it is.
_IGNORED_MARKS = frozenset(["ـ", "ٰ", *map(chr, range(0x064B, 0x0660))])

NAME_MAX = 200
CODE_MAX = 50

# The project's client and role columns, with their label in forms, errors and Excel.
PROJECT_DETAILS = {
    "client_name": "Client",
    **{
        f"engineer{n}_{part}": f"{role} {part}"
        for n, role in PROJECT_ROLES.items()
        for part in ("name", "email")
    },
}


def _required(value: str, label: str, max_len: int = NAME_MAX) -> str:
    value = (value or "").strip()
    if not same_key(value):  # empty, or only invisible marks
        raise ValueError(f"{label} is required.")
    return _limited(value, label, max_len)


def _linkable_name(value: str, label: str, current: str | None = None) -> str:
    """Names of projects separate each other with ";" on the Recipients sheet."""
    value = _required(value, label)
    if ";" in value and value != current:
        raise ValueError(f"{label} cannot contain ';' (Excel links use it).")
    return value


def _project_code(value: str, current: str | None = None) -> str:
    """The code ends up in reference numbers and file names, so a bad one is
    refused when typed rather than when the first letter is sent."""
    from secretary.services.refs import CODE_RE  # refs imports the models too

    value = _limited(value.strip(), "Project code", CODE_MAX)
    if value and value != current and not CODE_RE.match(value):
        raise ValueError(
            "The project code may use only letters, digits, - _ and . "
            "(no spaces or slashes): it becomes part of the reference number."
        )
    return value


def _limited(value: str, label: str, max_len: int) -> str:
    # SQLite does not enforce column lengths, so enforce them here.
    if len(value) > max_len:
        raise ValueError(f"{label} must be at most {max_len} characters.")
    return value


def valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match((email or "").strip()))


def _optional_email(email: str) -> str:
    """Stripped and lower case; empty is fine (it is only needed to send)."""
    email = _limited((email or "").strip().lower(), "Email", 320)
    if email and not valid_email(email):
        raise ValueError(f"'{email}' is not a valid email address.")
    return email


def same_key(text: str) -> str:
    """Comparison key for duplicate checks: ignores case, Unicode form,
    Arabic diacritics and tatweel."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if c not in _IGNORED_MARKS)


def find_duplicate(
    session: Session, column, name: str, *conditions, exclude_id: int | None = None
):
    """Return the id of a row whose `column` matches `name` (loosely), if any."""
    stmt = select(column.class_.id, column).where(*conditions)
    wanted = same_key(name)
    for row_id, value in session.execute(stmt):
        if row_id != exclude_id and same_key(value) == wanted:
            return row_id
    return None


def _flush(session: Session, message: str) -> None:
    """Flush, turning a database uniqueness clash (e.g. a race between two
    browser tabs) into the same friendly error as the checks above."""
    try:
        session.flush()
    except IntegrityError:
        raise ValueError(message) from None


# ---- links ------------------------------------------------------------------
# Projects and recipients are independent. Each may optionally be linked to
# any number of the other kind.


def set_links(
    record: Project | Recipient,
    *,
    projects: list[Project] | None = None,
    recipients: list[Recipient] | None = None,
) -> None:
    """Replace the links of one record. A list left as None is not changed.
    A project has recipients and a recipient has projects; asking for
    anything else is a bug."""
    for name, value in (
        ("projects", projects),
        ("recipients", recipients),
    ):
        if value is not None:
            setattr(record, name, list(value))


# ---- recipients -------------------------------------------------------------


def _recipient_clash(name: str) -> str:
    return f"A recipient named '{name}' already exists (it may be archived)."


def _engineer(value: str) -> str:
    return _limited((value or "").strip(), "Engineer name", NAME_MAX)


def create_recipient(
    session: Session, name: str, address: str = "", engineer: str = ""
) -> Recipient:
    name = _required(name, "Recipient name")
    engineer = _engineer(engineer)
    if find_duplicate(session, Recipient.name, name):
        raise ValueError(_recipient_clash(name))
    recipient = Recipient(name=name, address=address.strip(), engineer=engineer)
    session.add(recipient)
    _flush(session, _recipient_clash(name))
    return recipient


def update_recipient(
    session: Session,
    recipient: Recipient,
    name: str,
    address: str,
    engineer: str | None = None,
) -> Recipient:
    """Change a recipient. An `engineer` of None keeps the stored one; empty
    text clears it."""
    name = _required(name, "Recipient name")
    checked = None if engineer is None else _engineer(engineer)
    if find_duplicate(session, Recipient.name, name, exclude_id=recipient.id):
        raise ValueError(_recipient_clash(name))
    recipient.name = name
    recipient.address = address.strip()
    if checked is not None:
        recipient.engineer = checked
    _flush(session, _recipient_clash(name))
    return recipient


def list_recipients(
    session: Session, include_archived: bool = False
) -> list[Recipient]:
    stmt = select(Recipient).order_by(func.lower(Recipient.name))
    if not include_archived:
        stmt = stmt.where(Recipient.archived.is_(False))
    return list(session.scalars(stmt))


# ---- projects ---------------------------------------------------------------


def _project_clash(name: str) -> str:
    return f"A project named '{name}' already exists (it may be archived)."


def _project_values(session: Session, custom_values: dict | None) -> dict:
    definitions = custom_fields.list_definitions(session, "project")
    return custom_fields.normalize_values(definitions, custom_values or {})


def _project_details(details: dict[str, str] | None) -> dict[str, str]:
    """The checked values of the client and engineer columns that were given."""
    checked = {}
    for column, value in (details or {}).items():
        label = PROJECT_DETAILS[column]  # an unknown column is a bug
        if column.endswith("_email"):
            try:
                checked[column] = _optional_email(value)
            except ValueError as e:
                raise ValueError(f"{label}: {e}") from None
        else:
            checked[column] = _limited((value or "").strip(), label, NAME_MAX)
    return checked


def create_project(
    session: Session,
    name: str,
    code: str = "",
    notes: str = "",
    custom_values: dict | None = None,
    details: dict[str, str] | None = None,
) -> Project:
    """Add a project. `details` holds the client text and the engineers by
    column name (see PROJECT_DETAILS)."""
    name = _linkable_name(name, "Project name")
    code = _project_code(code)
    checked = _project_details(details)
    if find_duplicate(session, Project.name, name):
        raise ValueError(_project_clash(name))
    project = Project(
        name=name,
        code=code,
        notes=notes,
        custom_values=_project_values(session, custom_values),
        **checked,
    )
    session.add(project)
    _flush(session, _project_clash(name))
    return project


def update_project(
    session: Session,
    project: Project,
    name: str,
    code: str,
    notes: str,
    status: str,
    custom_values: dict,
    details: dict[str, str] | None = None,
) -> Project:
    """Change a project. A column missing from `details` keeps its value."""
    name = _linkable_name(name, "Project name", project.name)
    code = _project_code(code, project.code)
    checked = _project_details(details)
    if status not in PROJECT_STATUSES:
        raise ValueError(f"Status must be one of {', '.join(PROJECT_STATUSES)}.")
    if find_duplicate(session, Project.name, name, exclude_id=project.id):
        raise ValueError(_project_clash(name))
    values = _project_values(session, custom_values)
    project.name = name
    project.code = code
    project.notes = notes
    project.status = status
    project.custom_values = values
    for column, value in checked.items():
        setattr(project, column, value)
    _flush(session, _project_clash(name))
    return project


def list_projects(session: Session, include_archived: bool = False) -> list[Project]:
    stmt = select(Project).order_by(func.lower(Project.name))
    if not include_archived:
        stmt = stmt.where(Project.archived.is_(False))
    return list(session.scalars(stmt))


# ---- deleting ---------------------------------------------------------------


def sent_count(session: Session, record: Project | Recipient) -> int:
    """How many send attempts (including failed ones) mention this record. For a
    recipient this includes letters that only used one of its hidden contacts."""
    if isinstance(record, Project):
        stmt = select(func.count()).where(Document.project_id == record.id)
    else:
        by_contact = select(document_contact.c.document_id).where(
            document_contact.c.contact_id.in_(
                select(Contact.id).where(Contact.authority_id == record.id)
            )
        )
        stmt = select(func.count()).where(
            (Document.recipient_id == record.id) | Document.id.in_(by_contact)
        )
    return session.scalar(stmt.select_from(Document))


def _refuse_if_sent(
    session: Session, record: Project | Recipient, what: str, label: str
) -> None:
    count = sent_count(session, record)
    if count:
        raise ValueError(
            f"{what} '{label}' has {count} letter(s) in the send log, so it "
            "cannot be deleted. Archive it instead to hide it."
        )


def delete_recipient(session: Session, recipient: Recipient) -> None:
    """Deletes the recipient (and its hidden contact rows), but only if no
    letter was ever addressed to it."""
    _refuse_if_sent(session, recipient, "Recipient", recipient.name)
    session.delete(recipient)
    session.flush()


def delete_project(session: Session, project: Project) -> None:
    _refuse_if_sent(session, project, "Project", project.name)
    session.delete(project)
    session.flush()


def set_archived(session: Session, record: Project | Recipient, flag: bool):
    """Archive or restore: an archived record is hidden from pickers but kept."""
    record.archived = flag
    session.flush()
