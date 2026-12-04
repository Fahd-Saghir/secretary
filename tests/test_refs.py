import datetime as dt

import pytest
from sqlalchemy.exc import IntegrityError

from secretary.services import directory, refs
from secretary.services import message_types as mts

D = dt.date(2026, 12, 4)


@pytest.fixture
def parts(session):
    client = directory.create_client(session, "Acme Co", "acme")
    other = directory.create_client(session, "Beta Ltd", "beta")
    mt = mts.create_message_type(session, "Invoice", "invoice", "free", "en")
    return client, other, mt


def test_default_format_and_sequence(session, parts):
    client, _, mt = parts
    assert refs.suggest_ref(session, mt, client, D) == "01-0001"
    assert refs.suggest_ref(session, mt, client, D) == "01-0001"  # no reservation
    assert [refs.reserve_ref(session, mt, client, D) for _ in range(3)] == [
        "01-0001",
        "01-0002",
        "01-0003",
    ]


def test_custom_format_with_all_tokens(session, parts):
    client, _, mt = parts
    mts.set_ref_format(
        session, mt, "{client}-{type}_{yy}{mm}{dd}-{seq:3}", "continuous"
    )
    assert refs.reserve_ref(session, mt, client, D) == "ACME-01_261204-001"


def test_yearly_sequence_restarts(session, parts):
    client, _, mt = parts
    mts.set_ref_format(session, mt, "{yyyy}-{seq:3}", "yearly")
    assert refs.reserve_ref(session, mt, client, D) == "2026-001"
    assert refs.reserve_ref(session, mt, client, D) == "2026-002"
    assert refs.reserve_ref(session, mt, client, dt.date(2027, 1, 1)) == "2027-001"
    assert refs.reserve_ref(session, mt, client, D) == "2026-003"  # back-dated


def test_per_client_sequences_are_independent(session, parts):
    client, other, mt = parts
    mts.set_ref_format(session, mt, "{client}-{seq:2}", "client")
    assert refs.reserve_ref(session, mt, client, D) == "ACME-01"
    assert refs.reserve_ref(session, mt, other, D) == "BETA-01"
    assert refs.reserve_ref(session, mt, client, D) == "ACME-02"


def test_sequences_are_per_message_type(session, parts):
    client, _, mt = parts
    second = mts.create_message_type(session, "NOC", "noc", "free", "en")
    refs.reserve_ref(session, mt, client, D)
    assert refs.suggest_ref(session, second, client, D) == "02-0001"


@pytest.mark.parametrize(
    "fmt, scope, message",
    [
        ("{client}", "continuous", "{seq}"),
        ("X-{seq}", "yearly", "year"),
        ("{yyyy}-{seq}", "client", "{client}"),
        ("", "yearly", "needs a format"),
        ("{nope}-{seq}", "continuous", "Unknown token"),
        ("{yyyy:4}-{seq}", "continuous", "width"),
        ("{seq:99}", "continuous", "width"),
        ("A/B-{seq}", "continuous", "fixed parts"),
        ("A:{seq}", "continuous", "fixed parts"),
        ("{seq}", "weekly", "scope"),
    ],
)
def test_format_validation(fmt, scope, message):
    with pytest.raises(ValueError, match=message):
        refs.validate_format(fmt, scope)


def test_two_types_cannot_share_a_format(session, parts):
    _, _, mt = parts
    other = mts.create_message_type(session, "NOC", "noc", "free", "en")
    mts.set_ref_format(session, mt, "{seq:4}", "continuous")
    with pytest.raises(ValueError, match="already uses this format"):
        mts.set_ref_format(session, other, "{seq:4}", "continuous")
    mts.set_ref_format(session, other, "{type}-{seq:4}", "continuous")


def test_client_without_abbreviation_is_a_clear_error(session, parts):
    _, _, mt = parts
    bare = directory.create_client(session, "No Code Ltd")
    mts.set_ref_format(session, mt, "{client}-{seq}", "continuous")
    with pytest.raises(ValueError, match="needs a short abbreviation"):
        refs.suggest_ref(session, mt, bare, D)
    # the failed attempt must not have used a number
    good = directory.create_client(session, "Ok Co", "OK")
    assert refs.suggest_ref(session, mt, good, D) == "OK-1"


def test_example_for_the_settings_screen():
    assert refs.example("{client}-{yyyy}-{seq:3}", "yearly").startswith("ACME-20")
    assert refs.example("", "continuous") == "01-0001"
    with pytest.raises(ValueError):
        refs.example("{bad}", "continuous")


def test_abbreviation_must_be_safe_for_ref_and_file_names(session):
    with pytest.raises(ValueError, match="only letters"):
        directory.create_client(session, "X", "A/B")
    assert directory.create_client(session, "Y", "ab-1").abbreviation == "AB-1"


def test_duplicate_ref_is_stopped_by_the_database(session, parts):
    from secretary.db.models import Document

    client, _, mt = parts
    project = directory.create_project(session, client, "P")

    def doc():
        return Document(
            ref="X-1",
            message_type_id=mt.id,
            client_id=client.id,
            project_id=project.id,
            language="en",
            doc_date=D,
        )

    session.add(doc())
    session.flush()
    session.add(doc())
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
