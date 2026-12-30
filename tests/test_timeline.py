import datetime as dt

import pytest

from secretary.db.models import Document
from secretary.services import directory, timeline
from secretary.services import message_types as mts


@pytest.fixture
def world(session):
    tower = directory.create_project(session, "Tower", "R18")
    mall = directory.create_project(session, "Mall", "R19")
    park = directory.create_project(session, "Park", "P1")
    noc = mts.create_message_type(session, "NOC", "en")
    pay = mts.create_message_type(session, "Payment", "en")
    return tower, mall, park, noc, pay


def _doc(session, n, project, mt, date, status="sent"):
    doc = Document(
        ref=f"R{n}",
        message_type_id=mt.id,
        project_id=project.id,
        language="en",
        doc_date=date,
        status=status,
    )
    session.add(doc)
    session.flush()
    return doc


def test_newest_first_and_scoped_to_project(session, world):
    tower, mall, park, noc, _ = world
    _doc(session, 1, tower, noc, dt.date(2026, 1, 5))
    _doc(session, 2, mall, noc, dt.date(2026, 3, 5))
    _doc(session, 3, park, noc, dt.date(2026, 2, 5))
    everything = [d.ref for d, _ in timeline.list_documents(session)]
    assert everything == ["R2", "R3", "R1"]
    only_park = [d.ref for d, _ in timeline.list_documents(session, park.id)]
    assert only_park == ["R3"]


def test_filters(session, world):
    tower, mall, _, noc, pay = world
    _doc(session, 1, tower, noc, dt.date(2026, 1, 5))
    _doc(session, 2, tower, pay, dt.date(2026, 2, 5), status="failed")
    _doc(session, 3, mall, pay, dt.date(2026, 3, 5))

    def refs(**kw):
        return sorted(d.ref for d, _ in timeline.list_documents(session, **kw))

    assert refs(project_id=tower.id) == ["R1", "R2"]
    assert refs(message_type_id=pay.id) == ["R2", "R3"]
    assert refs(status="failed") == ["R2"]
    assert refs(date_from=dt.date(2026, 2, 5), date_to=dt.date(2026, 2, 28)) == ["R2"]
    assert refs(limit=1) == ["R3"]


def test_project_header_lists_filled_fields_only(session, world):
    tower, *_ = world
    assert timeline.project_header(session, tower) == [
        ("Code", "R18"),
        ("Status", tower.status),
    ]
    tower.code = "T-1"
    assert timeline.project_header(session, tower)[0] == ("Code", "T-1")
