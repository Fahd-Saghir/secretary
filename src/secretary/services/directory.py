"""Clients, contacts and projects: create, edit, list, archive.

Records are archived rather than deleted so history stays intact.
"""

from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from secretary.db.models import Client, Contact, Project

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PROJECT_STATUSES = ("active", "closed")


def _required(value: str, label: str) -> str:
    value = (value or "").strip()
    if not value:
        raise ValueError(f"{label} is required.")
    return value


def valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match((email or "").strip()))


# ---- clients ----------------------------------------------------------------


def create_client(
    session: Session, name: str, abbreviation: str = "", notes: str = ""
) -> Client:
    name = _required(name, "Client name")
    exists = session.scalar(
        select(Client).where(func.lower(Client.name) == name.lower())
    )
    if exists:
        raise ValueError(f"A client named '{name}' already exists.")
    client = Client(name=name, abbreviation=abbreviation.strip().upper(), notes=notes)
    session.add(client)
    session.flush()
    return client


def update_client(
    session: Session, client: Client, name: str, abbreviation: str, notes: str
) -> Client:
    name = _required(name, "Client name")
    clash = session.scalar(
        select(Client).where(
            func.lower(Client.name) == name.lower(), Client.id != client.id
        )
    )
    if clash:
        raise ValueError(f"A client named '{name}' already exists.")
    client.name = name
    client.abbreviation = abbreviation.strip().upper()
    client.notes = notes
    session.flush()
    return client


def list_clients(session: Session, include_archived: bool = False) -> list[Client]:
    stmt = select(Client).order_by(func.lower(Client.name))
    if not include_archived:
        stmt = stmt.where(Client.archived.is_(False))
    return list(session.scalars(stmt))


# ---- contacts ---------------------------------------------------------------


def _check_contact(
    session: Session, client_id: int, email: str, exclude_id: int | None = None
) -> str:
    email = _required(email, "Email").lower()
    if not valid_email(email):
        raise ValueError(f"'{email}' is not a valid email address.")
    stmt = select(Contact).where(
        Contact.client_id == client_id, func.lower(Contact.email) == email
    )
    if exclude_id is not None:
        stmt = stmt.where(Contact.id != exclude_id)
    if session.scalar(stmt):
        raise ValueError(f"This client already has a contact with email {email}.")
    return email


def create_contact(
    session: Session,
    client: Client,
    name: str,
    email: str,
    role: str = "",
    language: str = "",
) -> Contact:
    name = _required(name, "Contact name")
    email = _check_contact(session, client.id, email)
    contact = Contact(
        client_id=client.id, name=name, email=email, role=role, language=language
    )
    session.add(contact)
    session.flush()
    return contact


def update_contact(
    session: Session,
    contact: Contact,
    name: str,
    email: str,
    role: str,
    language: str,
) -> Contact:
    contact.name = _required(name, "Contact name")
    contact.email = _check_contact(session, contact.client_id, email, contact.id)
    contact.role = role
    contact.language = language
    session.flush()
    return contact


def list_contacts(
    session: Session, client: Client, include_archived: bool = False
) -> list[Contact]:
    stmt = (
        select(Contact)
        .where(Contact.client_id == client.id)
        .order_by(func.lower(Contact.name))
    )
    if not include_archived:
        stmt = stmt.where(Contact.archived.is_(False))
    return list(session.scalars(stmt))


# ---- projects ---------------------------------------------------------------


def create_project(
    session: Session,
    client: Client,
    name: str,
    code: str = "",
    notes: str = "",
    custom_values: dict | None = None,
) -> Project:
    name = _required(name, "Project name")
    exists = session.scalar(
        select(Project).where(
            Project.client_id == client.id, func.lower(Project.name) == name.lower()
        )
    )
    if exists:
        raise ValueError(f"This client already has a project named '{name}'.")
    project = Project(
        client_id=client.id,
        name=name,
        code=code.strip(),
        notes=notes,
        custom_values=custom_values or {},
    )
    session.add(project)
    session.flush()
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
    name = _required(name, "Project name")
    if status not in PROJECT_STATUSES:
        raise ValueError(f"Status must be one of {', '.join(PROJECT_STATUSES)}.")
    clash = session.scalar(
        select(Project).where(
            Project.client_id == project.client_id,
            func.lower(Project.name) == name.lower(),
            Project.id != project.id,
        )
    )
    if clash:
        raise ValueError(f"This client already has a project named '{name}'.")
    project.name = name
    project.code = code.strip()
    project.notes = notes
    project.status = status
    project.custom_values = custom_values
    session.flush()
    return project


def list_projects(
    session: Session, client: Client, include_archived: bool = False
) -> list[Project]:
    stmt = (
        select(Project)
        .where(Project.client_id == client.id)
        .order_by(func.lower(Project.name))
    )
    if not include_archived:
        stmt = stmt.where(Project.archived.is_(False))
    return list(session.scalars(stmt))


def set_archived(session: Session, record: Client | Contact | Project, flag: bool):
    record.archived = flag
    session.flush()
