import datetime as dt

import pytest
from sqlalchemy.exc import IntegrityError

from secretary.db.models import Document
from secretary.services import directory, refs
from secretary.services import message_types as mts

D = dt.date(2026, 12, 4)


@pytest.fixture
def parts(session):
    r18 = directory.create_project(session, "Tower", "R18")
    r19 = directory.create_project(session, "Bridge", "R19")
    mt = mts.create_message_type(session, "Invoice", "en")
    return r18, r19, mt


def _use(session, mt, project, ref):
    session.add(
        Document(
            ref=ref,
            message_type_id=mt.id,
            project_id=project.id,
            language="en",
            doc_date=D,
        )
    )
    session.flush()


def test_ref_is_srm_project_code_and_number(session, parts):
    r18, _, _ = parts
    assert refs.suggest_ref(session, r18) == "SRM/R18/001"
    assert refs.suggest_ref(session, r18) == "SRM/R18/001"  # nothing reserved yet
    assert [refs.reserve_ref(session, r18) for _ in range(3)] == [
        "SRM/R18/001",
        "SRM/R18/002",
        "SRM/R18/003",
    ]
    assert refs.example() == "SRM/R18/011"


def test_each_project_counts_on_its_own(session, parts):
    r18, r19, _ = parts
    refs.reserve_ref(session, r18)
    refs.reserve_ref(session, r18)
    assert refs.reserve_ref(session, r19) == "SRM/R19/001"
    assert refs.suggest_ref(session, r18) == "SRM/R18/003"


def test_every_message_type_shares_the_project_counter(session, parts):
    r18, _, mt = parts
    other = mts.create_message_type(session, "NOC", "en")
    _use(session, mt, r18, refs.reserve_ref(session, r18))
    _use(session, other, r18, refs.reserve_ref(session, r18))
    assert refs.suggest_ref(session, r18) == "SRM/R18/003"


def test_project_without_code_is_a_clear_error(session, parts):
    bare = directory.create_project(session, "No code")
    with pytest.raises(ValueError, match="needs a project code"):
        refs.suggest_ref(session, bare)
    with pytest.raises(ValueError, match="needs a project code"):
        refs.reserve_ref(session, bare)


def test_project_code_must_be_safe_for_refs_and_file_names(session, parts):
    odd = directory.create_project(session, "Odd", "AB")
    odd.code = "A B"  # a code saved before codes were checked when typed
    with pytest.raises(ValueError, match="only letters"):
        refs.suggest_ref(session, odd)


def test_taken_ref_is_skipped_ignoring_case(session, parts):
    r18, _, mt = parts
    twin = directory.create_project(session, "Twin", "r18")  # same code
    _use(session, mt, r18, refs.reserve_ref(session, r18))
    assert (
        refs.suggest_ref(session, twin) == "SRM/r18/002"
    )  # 001 is taken (ignoring case)
    assert refs.reserve_ref(session, twin) == "SRM/r18/002"
    assert refs.suggest_ref(session, twin) == "SRM/r18/003"


def test_ref_longer_than_a_file_name_part_is_refused(session, parts):
    long = directory.create_project(session, "Long", "x")
    long.code = "x" * 55  # saved before the 50-character limit existed
    with pytest.raises(ValueError, match="longer than"):
        refs.suggest_ref(session, long)


def test_duplicate_ref_is_stopped_by_the_database(session, parts):
    r18, _, mt = parts

    def doc():
        return Document(
            ref="X-1",
            message_type_id=mt.id,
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
