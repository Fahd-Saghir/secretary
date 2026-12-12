import datetime as dt

import pytest
from sqlalchemy.exc import IntegrityError

from secretary.db.models import Document
from secretary.services import directory, refs
from secretary.services import message_types as mts

D = dt.date(2026, 12, 4)


@pytest.fixture
def parts(session):
    client = directory.create_client(session, "Acme Co", "acme")
    r18 = directory.create_project(session, client, "Tower", "R18")
    r19 = directory.create_project(session, client, "Bridge", "R19")
    mt = mts.create_message_type(session, "Invoice", "en")
    return client, r18, r19, mt


def _use(session, mt, client, project, ref):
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


def test_ref_is_srm_project_code_and_number(session, parts):
    _, r18, _, _ = parts
    assert refs.suggest_ref(session, r18) == "SRM/R18/001"
    assert refs.suggest_ref(session, r18) == "SRM/R18/001"  # nothing reserved yet
    assert [refs.reserve_ref(session, r18) for _ in range(3)] == [
        "SRM/R18/001",
        "SRM/R18/002",
        "SRM/R18/003",
    ]
    assert refs.example() == "SRM/R18/011"


def test_each_project_counts_on_its_own(session, parts):
    _, r18, r19, _ = parts
    refs.reserve_ref(session, r18)
    refs.reserve_ref(session, r18)
    assert refs.reserve_ref(session, r19) == "SRM/R19/001"
    assert refs.suggest_ref(session, r18) == "SRM/R18/003"


def test_every_message_type_shares_the_project_counter(session, parts):
    client, r18, _, mt = parts
    other = mts.create_message_type(session, "NOC", "en")
    _use(session, mt, client, r18, refs.reserve_ref(session, r18))
    _use(session, other, client, r18, refs.reserve_ref(session, r18))
    assert refs.suggest_ref(session, r18) == "SRM/R18/003"


def test_project_without_code_is_a_clear_error(session, parts):
    client, _, _, _ = parts
    bare = directory.create_project(session, client, "No code")
    with pytest.raises(ValueError, match="needs a project code"):
        refs.suggest_ref(session, bare)
    with pytest.raises(ValueError, match="needs a project code"):
        refs.reserve_ref(session, bare)


def test_project_code_must_be_safe_for_refs_and_file_names(session, parts):
    client, _, _, _ = parts
    odd = directory.create_project(session, client, "Odd", "AB")
    odd.code = "A B"  # a code saved before codes were checked when typed
    with pytest.raises(ValueError, match="only letters"):
        refs.suggest_ref(session, odd)


def test_taken_ref_is_skipped_ignoring_case(session, parts):
    client, r18, _, mt = parts
    twin = directory.create_project(session, client, "Twin", "r18")  # same code
    _use(session, mt, client, r18, refs.reserve_ref(session, r18))
    assert (
        refs.suggest_ref(session, twin) == "SRM/r18/002"
    )  # 001 is taken (ignoring case)
    assert refs.reserve_ref(session, twin) == "SRM/r18/002"
    assert refs.suggest_ref(session, twin) == "SRM/r18/003"


def test_ref_longer_than_a_file_name_part_is_refused(session, parts):
    client, _, _, _ = parts
    long = directory.create_project(session, client, "Long", "x")
    long.code = "x" * 55  # saved before the 50-character limit existed
    with pytest.raises(ValueError, match="longer than"):
        refs.suggest_ref(session, long)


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


def test_abbreviation_must_be_safe_for_ref_and_file_names(session):
    with pytest.raises(ValueError, match="only letters"):
        directory.create_client(session, "X", "A/B")
    assert directory.create_client(session, "Y", "ab-1").abbreviation == "AB-1"


def test_duplicate_ref_is_stopped_by_the_database(session, parts):
    client, r18, _, mt = parts

    def doc():
        return Document(
            ref="X-1",
            message_type_id=mt.id,
            client_id=client.id,
            project_id=r18.id,
            language="en",
            doc_date=D,
        )

    session.add(doc())
    session.flush()
    session.add(doc())
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
