"""Clients, contacts and projects: create, edit, list, archive.

Records that were ever sent to can only be archived; unused ones can be deleted.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from secretary.db.models import Client, Contact, Document, Project
from secretary.services import custom_fields
from secretary.services.refs import ABBREVIATION_RE

# No commas, semicolons, brackets or quotes: they would split an address list.
_PART = r"[^@\s,;<>()\[\]\"]+"
_EMAIL_RE = re.compile(rf"^{_PART}@{_PART}\.{_PART}$")
PROJECT_STATUSES = ("active", "closed")

# Arabic tatweel and vowel marks: they do not change which word it is.
_IGNORED_MARKS = frozenset(["ـ", "ٰ", *map(chr, range(0x064B, 0x0660))])

NAME_MAX = 200
CODE_MAX = 50
ABBREVIATION_MAX = 20


def _required(value: str, label: str, max_len: int = NAME_MAX) -> str:
    value = (value or "").strip()
    if not same_key(value):  # empty, or only invisible marks
        raise ValueError(f"{label} is required.")
    return _limited(value, label, max_len)


def _linkable_name(value: str, label: str, current: str | None = None) -> str:
    """Names of clients and projects separate each other with ";" in Excel."""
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


def _abbreviation(value: str) -> str:
    value = _limited(value.strip().upper(), "Abbreviation", ABBREVIATION_MAX)
    if value and not ABBREVIATION_RE.match(value):
        raise ValueError("The abbreviation may use only letters, digits, - and _.")
    return value


def valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match((email or "").strip()))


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


# ---- clients ----------------------------------------------------------------


def _clash_message(name: str) -> str:
    return f"A client named '{name}' already exists (it may be archived)."


def _check_abbreviation_free(
    session: Session, abbreviation: str, exclude_id: int | None = None
) -> None:
    if abbreviation and find_duplicate(
        session, Client.abbreviation, abbreviation, exclude_id=exclude_id
    ):
        raise ValueError(
            f"Another client already uses the abbreviation {abbreviation} "
            "(it may be archived)."
        )


def create_client(
    session: Session,
    name: str,
    abbreviation: str = "",
    notes: str = "",
    address: str = "",
) -> Client:
    name = _linkable_name(name, "Client name")
    abbreviation = _abbreviation(abbreviation)
    _check_abbreviation_free(session, abbreviation)
    if find_duplicate(session, Client.name, name):
        raise ValueError(_clash_message(name))
    client = Client(
        name=name, abbreviation=abbreviation, notes=notes, address=address.strip()
    )
    session.add(client)
    _flush(session, _clash_message(name))
    return client


def update_client(
    session: Session,
    client: Client,
    name: str,
    abbreviation: str,
    notes: str,
    address: str = "",
) -> Client:
    name = _linkable_name(name, "Client name", client.name)
    if abbreviation.strip().upper() != client.abbreviation:  # leave old values be
        abbreviation = _abbreviation(abbreviation)
        _check_abbreviation_free(session, abbreviation, exclude_id=client.id)
    else:
        abbreviation = client.abbreviation
    if find_duplicate(session, Client.name, name, exclude_id=client.id):
        raise ValueError(_clash_message(name))
    client.name = name
    client.abbreviation = abbreviation
    client.notes = notes
    client.address = address.strip()
    _flush(session, _clash_message(name))
    return client


def list_clients(session: Session, include_archived: bool = False) -> list[Client]:
    stmt = select(Client).order_by(func.lower(Client.name))
    if not include_archived:
        stmt = stmt.where(Client.archived.is_(False))
    return list(session.scalars(stmt))


# ---- links ------------------------------------------------------------------
# Clients, projects and contacts are independent. Each may optionally be linked
# to any number of the other kinds.


def set_links(
    record: Client | Project | Contact,
    *,
    clients: list[Client] | None = None,
    projects: list[Project] | None = None,
    contacts: list[Contact] | None = None,
) -> None:
    """Replace the links of one record. A list left as None is not changed.
    A client has projects and contacts, a project has clients and contacts, a
    contact has clients and projects; asking for anything else is a bug."""
    for name, value in (
        ("clients", clients),
        ("projects", projects),
        ("contacts", contacts),
    ):
        if value is not None:
            setattr(record, name, list(value))


LINK_MODES = ("add", "replace", "remove")


def link_projects_to_clients(
    projects: list[Project], clients: list[Client], mode: str
) -> None:
    """Change which clients several projects serve. `add` keeps their current
    clients, `replace` makes the given clients the only ones (a move; an empty
    list unlinks them all) and `remove` drops the given clients."""
    if mode not in LINK_MODES:
        raise ValueError(f"Unknown action '{mode}'.")
    if mode != "replace" and not clients:
        raise ValueError("Choose at least one client.")
    for project in projects:
        current = list(project.clients)
        if mode == "add":
            project.clients = current + [c for c in clients if c not in current]
        elif mode == "remove":
            project.clients = [c for c in current if c not in clients]
        else:
            project.clients = list(clients)


# ---- contacts ---------------------------------------------------------------


def _clash_contact(email: str) -> str:
    return f"A contact with email {email} already exists (it may be archived)."


def _check_contact(session: Session, email: str, exclude_id: int | None = None) -> str:
    email = _required(email, "Email", 320).lower()
    if not valid_email(email):
        raise ValueError(f"'{email}' is not a valid email address.")
    stmt = select(Contact.id).where(func.lower(Contact.email) == email)
    if exclude_id is not None:
        stmt = stmt.where(Contact.id != exclude_id)
    if session.scalar(stmt):
        raise ValueError(_clash_contact(email))
    return email


def create_contact(
    session: Session,
    client: Client | None,
    name: str,
    email: str,
    role: str = "",
    language: str = "",
) -> Contact:
    """Add a contact. `client` is optional: when given, the contact is linked
    to it (more links can be set with set_links)."""
    name = _required(name, "Contact name")
    email = _check_contact(session, email)
    contact = Contact(
        name=name,
        email=email,
        role=_limited(role, "Role", NAME_MAX),
        language=language,
    )
    if client is not None:
        contact.clients.append(client)
    session.add(contact)
    _flush(session, _clash_contact(email))
    return contact


def update_contact(
    session: Session,
    contact: Contact,
    name: str,
    email: str,
    role: str,
    language: str,
) -> Contact:
    name = _required(name, "Contact name")
    email = _check_contact(session, email, contact.id)
    role = _limited(role, "Role", NAME_MAX)
    contact.name = name
    contact.email = email
    contact.role = role
    contact.language = language
    _flush(session, _clash_contact(email))
    return contact


def list_contacts(
    session: Session, client: Client | None = None, include_archived: bool = False
) -> list[Contact]:
    """All contacts, or only those linked to `client`."""
    stmt = select(Contact).order_by(func.lower(Contact.name))
    if client is not None:
        stmt = stmt.where(Contact.clients.any(Client.id == client.id))
    if not include_archived:
        stmt = stmt.where(Contact.archived.is_(False))
    return list(session.scalars(stmt))


# ---- projects ---------------------------------------------------------------


def _project_clash(name: str) -> str:
    return f"A project named '{name}' already exists (it may be archived)."


def _project_values(session: Session, custom_values: dict | None) -> dict:
    definitions = custom_fields.list_definitions(session, "project")
    return custom_fields.normalize_values(definitions, custom_values or {})


def create_project(
    session: Session,
    client: Client | None,
    name: str,
    code: str = "",
    notes: str = "",
    custom_values: dict | None = None,
) -> Project:
    """Add a project. `client` is optional: when given, the project is linked
    to it (more links can be set with set_links)."""
    name = _linkable_name(name, "Project name")
    code = _project_code(code)
    if find_duplicate(session, Project.name, name):
        raise ValueError(_project_clash(name))
    project = Project(
        name=name,
        code=code,
        notes=notes,
        custom_values=_project_values(session, custom_values),
    )
    if client is not None:
        project.clients.append(client)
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
) -> Project:
    name = _linkable_name(name, "Project name", project.name)
    code = _project_code(code, project.code)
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
    _flush(session, _project_clash(name))
    return project


def list_projects(
    session: Session, client: Client | None = None, include_archived: bool = False
) -> list[Project]:
    """All projects, or only those linked to `client`."""
    stmt = select(Project).order_by(func.lower(Project.name))
    if client is not None:
        stmt = stmt.where(Project.clients.any(Client.id == client.id))
    if not include_archived:
        stmt = stmt.where(Project.archived.is_(False))
    return list(session.scalars(stmt))


# ---- deleting ---------------------------------------------------------------


def sent_count(session: Session, record: Client | Project) -> int:
    """How many send attempts (including failed ones) mention this record."""
    column = Document.client_id if isinstance(record, Client) else Document.project_id
    return session.scalar(
        select(func.count()).select_from(Document).where(column == record.id)
    )


def _refuse_if_sent(session: Session, record: Client | Project, what: str) -> None:
    count = sent_count(session, record)
    if count:
        raise ValueError(
            f"{what} '{record.name}' has {count} letter(s) in the send log, so it "
            "cannot be deleted. Archive it instead to hide it."
        )


def delete_contact(session: Session, contact: Contact) -> None:
    """Always allowed: sent letters keep their own copy of the addresses."""
    session.delete(contact)
    session.flush()


def delete_project(session: Session, project: Project) -> None:
    _refuse_if_sent(session, project, "Project")
    session.delete(project)
    session.flush()


def delete_client(session: Session, client: Client) -> None:
    """Deletes the client (its contacts and projects stay, just unlinked), but
    only if nothing was ever sent to it."""
    _refuse_if_sent(session, client, "Client")
    session.delete(client)
    session.flush()


def set_archived(session: Session, record: Client | Contact | Project, flag: bool):
    """Archive or restore: an archived record is hidden from pickers but kept."""
    record.archived = flag
    session.flush()
