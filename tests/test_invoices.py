import datetime as dt
from decimal import Decimal

import pytest

from secretary.db.models import Document
from secretary.services import directory, invoices
from secretary.services import message_types as mts

TODAY = dt.date(2026, 12, 4)


@pytest.fixture
def world(session):
    client = directory.create_client(session, "Acme", "ACME")
    other = directory.create_client(session, "Beta", "BETA")
    project = directory.create_project(session, client, "Tower")
    other_project = directory.create_project(session, other, "Mall")
    mt = mts.create_message_type(session, "Invoice", "invoice", "free", "en")
    mts.add_field(session, mt, "Amount", "number")
    mts.add_field(session, mt, "Due", "date")
    mts.set_invoice_tracking(session, mt, True, "amount", "due")
    return client, project, other_project, mt


def _invoice(session, world, n, amount, due, project=None):
    _, default_project, _, mt = world
    project = project or default_project
    doc = Document(
        ref=f"R{n}",
        message_type_id=mt.id,
        client_id=project.client_id,
        project_id=project.id,
        language="en",
        doc_date=dt.date(2026, 11, 1),
        status="sent",
        params={"amount": amount, "due": due},
    )
    session.add(doc)
    session.flush()
    return invoices.create_for_document(session, doc)


def test_terms_validation(world):
    mt = world[3]
    issued = dt.date(2026, 11, 1)
    assert invoices.terms(mt, {"amount": "10.50", "due": "2027-01-02"}, issued) == (
        Decimal("10.50"),
        dt.date(2027, 1, 2),
    )
    assert invoices.terms(mt, {"amount": "5", "due": ""}, issued)[1] is None
    with pytest.raises(ValueError, match="before the invoice date"):
        invoices.terms(mt, {"amount": "5", "due": "2026-10-31"}, issued)
    for bad in ("", "0", "-1"):
        with pytest.raises(ValueError):
            invoices.terms(mt, {"amount": bad}, issued)


def test_status_from_dates(session, world):
    a = _invoice(session, world, 1, "100", "2026-12-31")
    b = _invoice(session, world, 2, "100", "2026-12-01")
    c = _invoice(session, world, 3, "100", "")
    assert [invoices.status(i, TODAY) for i in (a, b, c)] == ["sent", "overdue", "sent"]
    b.paid_date = TODAY
    assert invoices.status(b, TODAY) == "paid"
    a.due_date = TODAY  # due today is not overdue yet
    assert invoices.status(a, TODAY) == "sent"


def test_only_tracked_types_create_invoices(session, world):
    mt = world[3]
    mts.set_invoice_tracking(session, mt, False)
    assert _invoice(session, world, 1, "100", "") is None


def test_totals_and_filters(session, world):
    _invoice(session, world, 1, "100.25", "2026-12-31")
    _invoice(session, world, 2, "200", "2026-12-01")  # overdue
    paid = _invoice(session, world, 3, "999", "2026-11-20")
    _invoice(session, world, 4, "50", "2026-12-10", project=world[2])  # other client
    invoices.mark_paid(session, paid, TODAY, TODAY)

    everything = invoices.list_invoices(session, TODAY)
    assert invoices.totals(everything, TODAY) == {
        "outstanding": Decimal("350.25"),
        "outstanding_count": 3,
        "overdue": Decimal(200),
        "overdue_count": 1,
    }
    acme = invoices.list_invoices(session, TODAY, client_id=world[0].id)
    assert {i.document.ref for i in acme} == {"R1", "R2", "R3"}
    assert [
        i.document.ref for i in invoices.list_invoices(session, TODAY, state="overdue")
    ] == ["R2"]
    assert [
        i.document.ref for i in invoices.list_invoices(session, TODAY, state="paid")
    ] == ["R3"]
    assert {
        i.document.ref for i in invoices.list_invoices(session, TODAY, state="sent")
    } == {"R1", "R4"}
    by_project = invoices.list_invoices(session, TODAY, project_id=world[2].id)
    assert [i.document.ref for i in by_project] == ["R4"]


def test_order_is_most_urgent_first_and_paid_last(session, world):
    _invoice(session, world, 1, "1", "2026-12-31")
    _invoice(session, world, 2, "1", "")
    _invoice(session, world, 3, "1", "2026-12-01")
    paid = _invoice(session, world, 4, "1", "2026-11-01")
    invoices.mark_paid(session, paid, TODAY, TODAY)
    refs = [i.document.ref for i in invoices.list_invoices(session, TODAY)]
    assert refs == ["R3", "R1", "R2", "R4"]


def test_mark_paid_rules(session, world):
    inv = _invoice(session, world, 1, "10", "")
    with pytest.raises(ValueError, match="future"):
        invoices.mark_paid(session, inv, dt.date(2026, 12, 5), TODAY)
    with pytest.raises(ValueError, match="before the invoice date"):
        invoices.mark_paid(session, inv, dt.date(2026, 10, 1), TODAY)
    invoices.mark_paid(session, inv, TODAY, TODAY)
    with pytest.raises(ValueError, match="already"):
        invoices.mark_paid(session, inv, TODAY, TODAY)
    invoices.mark_unpaid(session, inv)
    assert inv.paid_date is None
