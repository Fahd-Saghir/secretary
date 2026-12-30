"""Clients, projects, authorities and their contacts: create, edit, list, archive.

Records that were ever sent to can only be archived; unused ones can be deleted.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from secretary.db.models import (
    Authority,
    Client,
    Contact,
    Document,
    Project,
    document_contact,
)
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

ENGINEERS = (1, 2, 3)
# The project's client and engineer columns, with their label in forms, errors and Excel.
PROJECT_DETAILS = {
    "client_name": "Client",
    **{
        f"engineer{n}_{part}": f"Engineer {n} {part}"
        for n in ENGINEERS
        for part in ("name", "email")
    },
}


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
# Clients, projects and authorities are independent. Each may optionally be
# linked to any number of the other kinds.


def set_links(
    record: Client | Project | Authority,
    *,
    clients: list[Client] | None = None,
    projects: list[Project] | None = None,
    authorities: list[Authority] | None = None,
) -> None:
    """Replace the links of one record. A list left as None is not changed.
    A client has projects and authorities, a project has clients and
    authorities, an authority has clients and projects; asking for anything
    else is a bug."""
    for name, value in (
        ("clients", clients),
        ("projects", projects),
        ("authorities", authorities),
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


# ---- authorities and their contacts -----------------------------------------


def _authority_clash(name: str) -> str:
    return f"An authority named '{name}' already exists (it may be archived)."


def create_authority(session: Session, name: str, address: str = "") -> Authority:
    name = _required(name, "Authority name")
    if find_duplicate(session, Authority.name, name):
        raise ValueError(_authority_clash(name))
    authority = Authority(name=name, address=address.strip())
    session.add(authority)
    _flush(session, _authority_clash(name))
    return authority


def update_authority(
    session: Session, authority: Authority, name: str, address: str
) -> Authority:
    name = _required(name, "Authority name")
    if find_duplicate(session, Authority.name, name, exclude_id=authority.id):
        raise ValueError(_authority_clash(name))
    authority.name = name
    authority.address = address.strip()
    _flush(session, _authority_clash(name))
    return authority


def list_authorities(
    session: Session, include_archived: bool = False
) -> list[Authority]:
    stmt = select(Authority).order_by(func.lower(Authority.name))
    if not include_archived:
        stmt = stmt.where(Authority.archived.is_(False))
    return list(session.scalars(stmt))


def create_contact(
    session: Session,
    authority: Authority,
    title: str,
    name: str = "",
    email: str = "",
) -> Contact:
    """Add a contact to an authority. Two contacts may look the same."""
    contact = Contact(
        title=_required(title, "Title"),
        name=_limited(name.strip(), "Name", NAME_MAX),
        email=_optional_email(email),
    )
    authority.contacts.append(contact)
    session.flush()
    return contact


def update_contact(
    session: Session, contact: Contact, title: str, name: str, email: str
) -> Contact:
    title = _required(title, "Title")
    name = _limited(name.strip(), "Name", NAME_MAX)
    email = _optional_email(email)  # all checks pass before anything is changed
    contact.title, contact.name, contact.email = title, name, email
    session.flush()
    return contact


def list_contacts(
    session: Session, authority: Authority, include_archived: bool = False
) -> list[Contact]:
    """The contacts of one authority, oldest first."""
    stmt = (
        select(Contact).where(Contact.authority_id == authority.id).order_by(Contact.id)
    )
    if not include_archived:
        stmt = stmt.where(Contact.archived.is_(False))
    return list(session.scalars(stmt))


def contact_label(contact: Contact) -> str:
    """How a contact is shown everywhere: "Title – Name", or just the title."""
    return f"{contact.title} – {contact.name}" if contact.name else contact.title


def contact_choices(contacts: list[Contact]) -> dict[int, str]:
    """Picker labels by contact id. Contacts that would look the same also show
    their email (or "no email") so they can be told apart."""
    labels = [contact_label(c) for c in contacts]
    return {
        c.id: label + (f" <{c.email or 'no email'}>" if labels.count(label) > 1 else "")
        for c, label in zip(contacts, labels, strict=True)
    }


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
    client: Client | None,
    name: str,
    code: str = "",
    notes: str = "",
    custom_values: dict | None = None,
    details: dict[str, str] | None = None,
) -> Project:
    """Add a project. `client` is optional: when given, the project is linked
    to it (more links can be set with set_links). `details` holds the client
    text and the engineers by column name (see PROJECT_DETAILS)."""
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


_SENT_COLUMNS = {
    Client: Document.client_id,
    Project: Document.project_id,
    Authority: Document.authority_id,
}


def sent_count(session: Session, record: Client | Project | Authority | Contact) -> int:
    """How many send attempts (including failed ones) mention this record."""
    if isinstance(record, Contact):
        stmt = select(func.count()).where(document_contact.c.contact_id == record.id)
    else:
        column = _SENT_COLUMNS[type(record)]
        stmt = select(func.count()).select_from(Document).where(column == record.id)
    return session.scalar(stmt)


def _refuse_if_sent(
    session: Session,
    record: Client | Project | Authority | Contact,
    what: str,
    label: str,
) -> None:
    count = sent_count(session, record)
    if count:
        raise ValueError(
            f"{what} '{label}' has {count} letter(s) in the send log, so it "
            "cannot be deleted. Archive it instead to hide it."
        )


def delete_contact(session: Session, contact: Contact) -> None:
    _refuse_if_sent(session, contact, "Contact", contact_label(contact))
    session.delete(contact)
    session.flush()


def delete_authority(session: Session, authority: Authority) -> None:
    """Deletes the authority with its contacts, but only if no letter was ever
    addressed to it or to one of them."""
    _refuse_if_sent(session, authority, "Authority", authority.name)
    for contact in authority.contacts:
        _refuse_if_sent(session, contact, "Contact", contact_label(contact))
    session.delete(authority)
    session.flush()


def delete_project(session: Session, project: Project) -> None:
    _refuse_if_sent(session, project, "Project", project.name)
    session.delete(project)
    session.flush()


def delete_client(session: Session, client: Client) -> None:
    """Deletes the client (its authorities and projects stay, just unlinked), but
    only if nothing was ever sent to it."""
    _refuse_if_sent(session, client, "Client", client.name)
    session.delete(client)
    session.flush()


def set_archived(
    session: Session, record: Client | Project | Authority | Contact, flag: bool
):
    """Archive or restore: an archived record is hidden from pickers but kept."""
    record.archived = flag
    session.flush()
