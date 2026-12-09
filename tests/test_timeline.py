import datetime as dt

import pytest

from secretary.db.models import Document
from secretary.services import directory, timeline
from secretary.services import message_types as mts


@pytest.fixture
def world(session):
    client = directory.create_client(session, "Acme", "ACME")
    other = directory.create_client(session, "Beta", "BETA")
    tower = directory.create_project(session, client, "Tower", "R18")
    mall = directory.create_project(session, client, "Mall", "R19")
    foreign = directory.create_project(session, other, "Park", "P1")
    noc = mts.create_message_type(session, "NOC", "en")
    pay = mts.create_message_type(session, "Payment", "en")
    return client, tower, mall, foreign, noc, pay


def _doc(session, n, client, project, mt, date, status="sent"):
    doc = Document(
        ref=f"R{n}",
        message_type_id=mt.id,
        client_id=client.id,
        project_id=project.id,
        language="en",
        doc_date=date,
        status=status,
    )
    session.add(doc)
    session.flush()
    return doc


def test_newest_first_and_scoped_to_client(session, world):
    client, tower, mall, foreign, noc, _ = world
    _doc(session, 1, client, tower, noc, dt.date(2026, 1, 5))
    _doc(session, 2, client, mall, noc, dt.date(2026, 3, 5))
    _doc(session, 3, foreign.clients[0], foreign, noc, dt.date(2026, 2, 5))
    refs = [d.ref for d, _ in timeline.list_documents(session, client.id)]
    assert refs == ["R2", "R1"]


def test_filters(session, world):
    client, tower, mall, _, noc, pay = world
    _doc(session, 1, client, tower, noc, dt.date(2026, 1, 5))
    _doc(session, 2, client, tower, pay, dt.date(2026, 2, 5), status="failed")
    _doc(session, 3, client, mall, pay, dt.date(2026, 3, 5))

    def refs(**kw):
        return sorted(
            d.ref for d, _ in timeline.list_documents(session, client.id, **kw)
        )

    assert refs(project_id=tower.id) == ["R1", "R2"]
    assert refs(message_type_id=pay.id) == ["R2", "R3"]
    assert refs(status="failed") == ["R2"]
    assert refs(date_from=dt.date(2026, 2, 5), date_to=dt.date(2026, 2, 28)) == ["R2"]
    assert refs(limit=1) == ["R3"]


def test_project_header_lists_filled_fields_only(session, world):
    _, tower, *_ = world
    assert timeline.project_header(session, tower) == [
        ("Code", "R18"),
        ("Status", tower.status),
    ]
    tower.code = "T-1"
    assert timeline.project_header(session, tower)[0] == ("Code", "T-1")
