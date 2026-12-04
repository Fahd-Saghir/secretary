"""Invoice records: created when an invoice-type message is sent, then tracked
until marked paid. Sent / Overdue / Paid is worked out from the dates."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from secretary.db.models import Document, Invoice, MessageType
from secretary.services import custom_fields

STATUSES = {"sent": "Sent", "overdue": "Overdue", "paid": "Paid"}


def parse_params(mt: MessageType, raw: dict, issue_date: dt.date) -> dict:
    """The inputs of an invoice-type message: `amount` (required) and an
    optional `due_date`, as stored text. Other types take no inputs."""
    if not mt.tracked_as_invoice:
        return {}
    if not str(raw.get("amount") or "").strip():
        raise ValueError("Enter the invoice amount.")
    amount = custom_fields.parse_number(raw["amount"], "Amount")
    if Decimal(amount) <= 0:
        raise ValueError("The invoice amount must be more than zero.")
    due = raw.get("due_date")
    due_text = custom_fields.parse_date(due, "Due date") if due else ""
    if due_text and dt.date.fromisoformat(due_text) < issue_date:
        raise ValueError("The due date cannot be before the invoice date.")
    return {"amount": amount, "due_date": due_text}


def terms(params: dict) -> tuple[Decimal, dt.date | None]:
    """Amount and due date from validated message inputs."""
    due = params.get("due_date")
    return Decimal(params["amount"]), dt.date.fromisoformat(due) if due else None


def create_for_document(session: Session, doc: Document) -> Invoice | None:
    """Add the invoice record for a sent document, if its type is tracked."""
    mt = doc.message_type
    if not mt.tracked_as_invoice:
        return None
    amount, due = terms(doc.params)
    invoice = Invoice(document=doc, amount=str(amount), due_date=due)
    session.add(invoice)
    return invoice


def status(invoice: Invoice, today: dt.date) -> str:
    if invoice.paid_date:
        return "paid"
    if invoice.due_date and invoice.due_date < today:
        return "overdue"
    return "sent"


def list_invoices(
    session: Session,
    today: dt.date,
    client_id: int | None = None,
    project_id: int | None = None,
    state: str = "",
    limit: int | None = 500,
) -> list[Invoice]:
    """Most urgent first: unpaid by due date, then paid. Related names are
    loaded in one query. `state` is sent, overdue, paid or unpaid (sent +
    overdue); `limit=None` returns everything."""
    stmt = (
        select(Invoice)
        .join(Document)
        .options(
            joinedload(Invoice.document).joinedload(Document.client),
            joinedload(Invoice.document).joinedload(Document.project),
        )
        .order_by(
            Invoice.paid_date.is_not(None),
            Invoice.due_date.is_(None),
            Invoice.due_date,
            Invoice.id,
        )
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    if client_id:
        stmt = stmt.where(Document.client_id == client_id)
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    if state == "unpaid":
        stmt = stmt.where(Invoice.paid_date.is_(None))
    elif state == "paid":
        stmt = stmt.where(Invoice.paid_date.is_not(None))
    elif state == "overdue":
        stmt = stmt.where(Invoice.paid_date.is_(None), Invoice.due_date < today)
    elif state == "sent":
        stmt = stmt.where(
            Invoice.paid_date.is_(None),
            (Invoice.due_date.is_(None)) | (Invoice.due_date >= today),
        )
    return list(session.scalars(stmt))


def totals(invoices: list[Invoice], today: dt.date) -> dict:
    """Outstanding means unpaid (overdue ones included); overdue is a subset."""
    unpaid = [i for i in invoices if not i.paid_date]
    overdue = [i for i in unpaid if status(i, today) == "overdue"]
    return {
        "outstanding": sum((Decimal(i.amount) for i in unpaid), Decimal(0)),
        "outstanding_count": len(unpaid),
        "overdue": sum((Decimal(i.amount) for i in overdue), Decimal(0)),
        "overdue_count": len(overdue),
    }


def mark_paid(
    session: Session, invoice: Invoice, paid_date: dt.date, today: dt.date
) -> None:
    if invoice.paid_date:
        raise ValueError("This invoice is already marked as paid.")
    if paid_date > today:
        raise ValueError("The payment date cannot be in the future.")
    if paid_date < invoice.document.doc_date:
        raise ValueError("The payment date cannot be before the invoice date.")
    invoice.paid_date = paid_date
    session.flush()


def mark_unpaid(session: Session, invoice: Invoice) -> None:
    """Undo a mistaken 'paid'."""
    invoice.paid_date = None
    session.flush()
