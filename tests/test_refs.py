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


def test_types_sharing_a_format_never_get_the_same_ref(session, parts):
    from secretary.db.models import Document

    client, _, mt = parts
    other = mts.create_message_type(session, "NOC", "noc", "free", "en")
    project = directory.create_project(session, client, "P")
    mts.set_ref_format(session, mt, "{seq:4}", "continuous")
    mts.set_ref_format(session, other, "{seq:4}", "continuous")
    issued = []
    for message_type in (mt, other, mt, other):
        ref = refs.reserve_ref(session, message_type, client, D)
        session.add(
            Document(
                ref=ref,
                message_type_id=message_type.id,
                client_id=client.id,
                project_id=project.id,
                language="en",
                doc_date=D,
            )
        )
        session.flush()
        issued.append(ref)
    assert issued == ["0001", "0002", "0003", "0004"]


def _use(session, mt, client, project, ref):
    from secretary.db.models import Document

    session.add(
        Document(
            ref=ref,
            message_type_id=mt.id,
            client_id=client.id,
            project_id=project.id,
            language="en",
            doc_date=D,
        )
    )
    session.flush()


def test_ref_clash_ignoring_case_is_skipped(session, parts):
    client, _, mt = parts
    project = directory.create_project(session, client, "P")
    other = mts.create_message_type(session, "NOC", "noc", "free", "en")
    mts.set_ref_format(session, mt, "inv-{seq}", "continuous")
    mts.set_ref_format(session, other, "INV-{seq}", "continuous")
    assert refs.suggest_ref(session, mt, client, D) == "inv-1"
    _use(session, mt, client, project, refs.reserve_ref(session, mt, client, D))
    assert refs.suggest_ref(session, other, client, D) == "INV-2"  # inv-1 is taken


def test_changing_scope_after_use_continues_instead_of_colliding(session, parts):
    client, _, mt = parts
    project = directory.create_project(session, client, "P")
    mts.set_ref_format(session, mt, "{client}-{seq:3}", "continuous")
    for _ in range(3):
        _use(session, mt, client, project, refs.reserve_ref(session, mt, client, D))
    mts.set_ref_format(session, mt, "{client}-{seq:3}", "client")  # new sequence
    assert refs.suggest_ref(session, mt, client, D) == "ACME-004"
    assert refs.reserve_ref(session, mt, client, D) == "ACME-004"


def test_ref_longer_than_a_file_name_part_is_refused(session, parts):
    client, _, mt = parts
    mts.set_ref_format(session, mt, "x" * 70 + "{seq}", "continuous")
    with pytest.raises(ValueError, match="longer than"):
        refs.suggest_ref(session, mt, client, D)


def test_abbreviations_are_unique_and_legacy_ones_do_not_block_edits(session):
    acme = directory.create_client(session, "Acme", "ACME")
    with pytest.raises(ValueError, match="already uses the abbreviation"):
        directory.create_client(session, "Other", "acme")
    with pytest.raises(ValueError, match="already uses"):
        other = directory.create_client(session, "Other", "OTH")
        directory.update_client(session, other, "Other", "ACME", "")
    acme.abbreviation = "A&B"  # saved before the rule existed
    directory.update_client(session, acme, "Acme Ltd", "a&b", "new notes")
    assert (acme.name, acme.abbreviation) == ("Acme Ltd", "A&B")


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
