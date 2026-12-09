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
    project = directory.create_project(session, client, "Tower", "R18")
    other_project = directory.create_project(session, other, "Mall", "M1")
    mt = mts.create_message_type(session, "Invoice", "en", tracked_as_invoice=True)
    return client, project, other_project, mt


def _invoice(session, world, n, amount, due, project=None):
    _, default_project, _, mt = world
    project = project or default_project
    doc = Document(
        ref=f"R{n}",
        message_type_id=mt.id,
        client_id=project.clients[0].id,
        project_id=project.id,
        language="en",
        doc_date=dt.date(2026, 11, 1),
        status="sent",
        params={"amount": amount, "due_date": due},
    )
    session.add(doc)
    session.flush()
    return invoices.create_for_document(session, doc)


def test_parse_params_validation(world):
    mt = world[3]
    issued = dt.date(2026, 11, 1)
    assert invoices.parse_params(
        mt, {"amount": "1,250.50", "due_date": dt.date(2027, 1, 2)}, issued
    ) == {"amount": "1250.50", "due_date": "2027-01-02"}
    assert invoices.parse_params(mt, {"amount": 5, "due_date": ""}, issued) == {
        "amount": "5",
        "due_date": "",
    }
    assert invoices.parse_params(mt, {"amount": "5"}, issued)["due_date"] == ""
    with pytest.raises(ValueError, match="before the invoice date"):
        invoices.parse_params(mt, {"amount": "5", "due_date": "2026-10-31"}, issued)
    with pytest.raises(ValueError, match="valid date"):
        invoices.parse_params(mt, {"amount": "5", "due_date": "soon"}, issued)
    with pytest.raises(ValueError, match="Enter the invoice amount"):
        invoices.parse_params(mt, {"amount": " "}, issued)
    with pytest.raises(ValueError, match="Enter the invoice amount"):
        invoices.parse_params(mt, {}, issued)
    with pytest.raises(ValueError, match="must be a number"):
        invoices.parse_params(mt, {"amount": "abc"}, issued)
    for bad in ("0", "-1", "0.00"):
        with pytest.raises(ValueError, match="more than zero"):
            invoices.parse_params(mt, {"amount": bad}, issued)


def test_due_on_the_invoice_date_is_allowed(world):
    mt = world[3]
    day = dt.date(2026, 11, 1)
    assert invoices.parse_params(mt, {"amount": "1", "due_date": day}, day) == {
        "amount": "1",
        "due_date": "2026-11-01",
    }


def test_non_invoice_types_take_no_inputs(session, world):
    plain = mts.create_message_type(session, "Plain", "en")
    assert invoices.parse_params(plain, {"amount": "oops"}, TODAY) == {}
    assert invoices.parse_params(plain, {}, TODAY) == {}


def test_terms_reads_validated_params():
    assert invoices.terms({"amount": "10.50", "due_date": "2027-01-02"}) == (
        Decimal("10.50"),
        dt.date(2027, 1, 2),
    )
    assert invoices.terms({"amount": "5", "due_date": ""}) == (Decimal(5), None)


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
    mts.update_message_type(session, mt, mt.name, "", False)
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
