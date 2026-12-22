"""Timelines: documents sent to a client and/or project."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from secretary.db.models import Document, Invoice, Project
from secretary.services import custom_fields


def list_documents(
    session: Session,
    client_id: int | None = None,
    project_id: int | None = None,
    message_type_id: int | None = None,
    status: str = "",
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    limit: int = 500,
) -> list[tuple[Document, Invoice | None]]:
    """Newest first. Each row pairs a document with its invoice, if it has one.
    Related names are loaded in the same query."""
    stmt = (
        select(Document, Invoice)
        .outerjoin(Invoice, Invoice.document_id == Document.id)
        .options(
            joinedload(Document.message_type),
            joinedload(Document.project),
            joinedload(Document.authority),
            selectinload(Document.contacts),
        )
        .order_by(Document.doc_date.desc(), Document.id.desc())
        .limit(limit)
    )
    if client_id:
        stmt = stmt.where(Document.client_id == client_id)
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    if message_type_id:
        stmt = stmt.where(Document.message_type_id == message_type_id)
    if status:
        stmt = stmt.where(Document.status == status)
    if date_from:
        stmt = stmt.where(Document.doc_date >= date_from)
    if date_to:
        stmt = stmt.where(Document.doc_date <= date_to)
    return [(doc, invoice) for doc, invoice in session.execute(stmt).all()]


def project_header(session: Session, project: Project) -> list[tuple[str, str]]:
    """Label/value pairs for the top of a project timeline: the project's own
    details and its filled-in custom fields."""
    pairs = [("Status", project.status)]
    if project.code:
        pairs.insert(0, ("Code", project.code))
    for definition in custom_fields.list_definitions(session, "project"):
        value = project.custom_values.get(definition.key, "")
        if value:
            pairs.append((definition.label, value))
    return pairs
