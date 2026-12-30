import datetime as dt

import pytest

from secretary.db.models import Contact, Document, MessageType
from secretary.services import directory


def _letter(session, authority=None, contacts=()) -> Document:
    """A minimal send-log row addressed to an authority and contacts."""
    mt = MessageType(name=f"NOC {session.query(MessageType).count()}")
    project = directory.create_project(session, f"P{mt.name}", "R1")
    session.add(mt)
    session.flush()
    doc = Document(
        ref=f"REF-{mt.id}",
        message_type_id=mt.id,
        project_id=project.id,
        authority_id=authority.id if authority else None,
        contacts=list(contacts),
        language="en",
        doc_date=dt.date(2026, 1, 1),
    )
    session.add(doc)
    session.flush()
    return doc


def test_an_authority_can_be_created_listed_and_updated(session):
    authority = directory.create_authority(session, " SEWA ", " PO Box 1\nDubai ")
    assert (authority.name, authority.address) == ("SEWA", "PO Box 1\nDubai")
    directory.update_authority(session, authority, "SEWA Sharjah", "")
    assert directory.list_authorities(session) == [authority]
    assert (authority.name, authority.address) == ("SEWA Sharjah", "")


def test_authority_names_are_unique_ignoring_case_and_arabic_marks(session):
    directory.create_authority(session, "SEWA")
    directory.create_authority(session, "هيئة")
    for clash in ("sewa", "هَيْـئة"):
        with pytest.raises(ValueError, match="already exists"):
            directory.create_authority(session, clash)
    other = directory.create_authority(session, "Other")
    with pytest.raises(ValueError, match="already exists"):
        directory.update_authority(session, other, "SeWa", "")
    directory.update_authority(session, other, "OTHER", "own name is fine")
    assert len(directory.list_authorities(session)) == 3


def test_an_authority_needs_a_name(session):
    with pytest.raises(ValueError, match="required"):
        directory.create_authority(session, "  ")
    assert directory.list_authorities(session) == []


def test_archived_authorities_are_hidden_but_still_block_the_name(session):
    authority = directory.create_authority(session, "SEWA")
    directory.set_archived(session, authority, True)
    assert directory.list_authorities(session) == []
    assert directory.list_authorities(session, include_archived=True) == [authority]
    with pytest.raises(ValueError, match="may be archived"):
        directory.create_authority(session, "sewa")


def test_a_contact_needs_only_a_title(session):
    authority = directory.create_authority(session, "SEWA")
    contact = directory.create_contact(session, authority, " Plan Drawer ")
    assert (contact.title, contact.name, contact.email) == ("Plan Drawer", "", "")
    assert directory.list_contacts(session, authority) == [contact]
    with pytest.raises(ValueError, match="Title is required"):
        directory.create_contact(session, authority, " ", "Ali", "ali@x.com")
    assert len(directory.list_contacts(session, authority)) == 1


def test_contact_email_is_optional_but_must_be_valid(session):
    authority = directory.create_authority(session, "SEWA")
    contact = directory.create_contact(
        session, authority, "Engineer", "", " Sam@A.com "
    )
    assert contact.email == "sam@a.com"
    with pytest.raises(ValueError, match="valid email"):
        directory.create_contact(session, authority, "Bad", "", "nope")
    with pytest.raises(ValueError, match="at most"):
        directory.create_contact(session, authority, "T", "n" * 201)
    directory.update_contact(session, contact, "Engineer", "Sam", "")
    assert (contact.name, contact.email) == ("Sam", "")


def test_two_identical_contacts_are_allowed(session):
    authority = directory.create_authority(session, "SEWA")
    one = directory.create_contact(session, authority, "Engineer", "Sam", "a@x.com")
    two = directory.create_contact(session, authority, "Engineer", "Sam", "a@x.com")
    assert directory.list_contacts(session, authority) == [one, two]


def test_contacts_belong_to_one_authority_and_archived_ones_are_hidden(session):
    first = directory.create_authority(session, "A")
    second = directory.create_authority(session, "B")
    kept = directory.create_contact(session, first, "Engineer")
    gone = directory.create_contact(session, first, "Clerk")
    directory.create_contact(session, second, "Other")
    directory.set_archived(session, gone, True)
    assert directory.list_contacts(session, first) == [kept]
    assert directory.list_contacts(session, first, include_archived=True) == [
        kept,
        gone,
    ]


def test_contact_label_and_picker_labels(session):
    authority = directory.create_authority(session, "SEWA")
    drawer = directory.create_contact(session, authority, "Plan Drawer")
    ali = directory.create_contact(session, authority, "Plan Drawer", "Ali")
    assert directory.contact_label(drawer) == "Plan Drawer"
    assert directory.contact_label(ali) == "Plan Drawer – Ali"
    assert directory.contact_choices([drawer, ali]) == {
        drawer.id: "Plan Drawer",
        ali.id: "Plan Drawer – Ali",
    }


def test_picker_labels_show_the_email_when_two_contacts_look_alike(session):
    authority = directory.create_authority(session, "SEWA")
    a = directory.create_contact(session, authority, "Engineer", "Sam", "a@x.com")
    b = directory.create_contact(session, authority, "Engineer", "Sam")
    c = directory.create_contact(session, authority, "Clerk")
    assert directory.contact_choices([a, b, c]) == {
        a.id: "Engineer – Sam <a@x.com>",
        b.id: "Engineer – Sam <no email>",
        c.id: "Clerk",
    }


def test_failed_contact_update_leaves_object_untouched(session):
    authority = directory.create_authority(session, "SEWA")
    contact = directory.create_contact(session, authority, "Engineer", "Ann")
    with pytest.raises(ValueError):
        directory.update_contact(session, contact, "Chief", "New Name", "bad")
    assert (contact.title, contact.name) == ("Engineer", "Ann")


def test_project_names_are_unique(session):
    directory.create_project(session, "Tower")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_project(session, "tower")


def test_records_can_exist_without_links_and_be_linked_freely(session):
    project = directory.create_project(session, "Tower", "R1")
    authority = directory.create_authority(session, "SEWA")
    assert project.authorities == [] and authority.projects == []
    directory.set_links(project, authorities=[authority])
    assert authority.projects == [project]
    directory.set_links(project)  # None leaves the authorities as they are
    assert project.authorities == [authority]
    directory.set_links(authority, projects=[])
    assert project.authorities == []


def test_project_update_and_status(session):
    from secretary.services import custom_fields

    custom_fields.create_definition(session, "project", "X", "number")
    project = directory.create_project(session, "Tower", custom_values={"x": "1"})
    directory.update_project(
        session, project, "Tower 2", "T2", "", "closed", {"x": "2"}
    )
    assert (project.name, project.status, project.custom_values) == (
        "Tower 2",
        "closed",
        {"x": "2"},
    )
    with pytest.raises(ValueError, match="Status"):
        directory.update_project(session, project, "T", "", "", "weird", {})


def test_duplicate_names_ignore_unicode_form_and_arabic_marks(session):
    directory.create_project(session, "École")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_project(session, "école")
    directory.create_project(session, "شركة")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_project(session, "شـركَة")  # tatweel and a vowel mark


def test_database_clash_becomes_friendly_error(session):
    from secretary.db.models import Authority

    directory.create_authority(session, "Acme")
    session.add(Authority(name="Acme"))  # bypasses the service check (a race)
    with pytest.raises(ValueError, match="already exists"):
        directory._flush(session, "already exists")
    session.rollback()


def test_archived_records_are_hidden_but_can_be_restored(session):
    p = directory.create_project(session, "Site")
    directory.set_archived(session, p, True)
    assert directory.list_projects(session) == []
    assert directory.list_projects(session, include_archived=True) == [p]
    directory.set_archived(session, p, False)
    assert directory.list_projects(session) == [p]


def test_project_custom_values_are_validated_in_the_service(session):
    from secretary.services import custom_fields

    custom_fields.create_definition(session, "project", "PO", "number", required=True)
    with pytest.raises(ValueError, match="must be a number"):
        directory.create_project(session, "A", custom_values={"po": "abc"})
    with pytest.raises(ValueError, match="required"):
        directory.create_project(session, "B")
    p = directory.create_project(session, "C", custom_values={"po": "12", "junk": 1})
    assert p.custom_values == {"po": "12"}


def test_length_limits_enforced(session):
    with pytest.raises(ValueError, match="at most"):
        directory.create_project(session, "x" * 201)


def test_an_unused_authority_is_deleted_with_its_contacts_and_links(session):
    project = directory.create_project(session, "Tower")
    authority = directory.create_authority(session, "SEWA")
    directory.create_contact(session, authority, "Engineer")
    directory.set_links(authority, projects=[project])
    directory.delete_authority(session, authority)
    session.expire_all()
    assert directory.list_authorities(session, include_archived=True) == []
    assert project.authorities == []
    assert session.query(Contact).count() == 0


def test_a_used_authority_or_contact_cannot_be_deleted(session):
    authority = directory.create_authority(session, "SEWA")
    contact = directory.create_contact(session, authority, "Engineer", "Sam")
    spare = directory.create_contact(session, authority, "Clerk")
    _letter(session, authority, [contact])
    with pytest.raises(ValueError, match="Archive it instead"):
        directory.delete_authority(session, authority)
    with pytest.raises(ValueError, match="Archive it instead"):
        directory.delete_contact(session, contact)
    directory.delete_contact(session, spare)  # never used: can go
    assert directory.list_contacts(session, authority) == [contact]
    directory.set_archived(session, authority, True)  # archiving is always allowed


def test_an_authority_is_kept_when_one_of_its_contacts_was_used(session):
    """Old letters can name a contact whose authority is a different one."""
    one = directory.create_authority(session, "One")
    two = directory.create_authority(session, "Two")
    contact = directory.create_contact(session, two, "Engineer")
    _letter(session, one, [contact])
    with pytest.raises(ValueError, match="Engineer"):
        directory.delete_authority(session, two)


def test_latin_accents_are_distinct_but_arabic_marks_ignored(session):
    directory.create_authority(session, "Cafe")
    directory.create_authority(session, "Café")  # a different organisation


def test_name_of_only_marks_is_rejected(session):
    with pytest.raises(ValueError, match="required"):
        directory.create_authority(session, "ـ")


@pytest.mark.parametrize("bad", ["a,b@x.com", "<a@x.com>", "a;b@x.com", "a@x.c,om"])
def test_emails_that_break_address_lists_are_invalid(bad):
    assert not directory.valid_email(bad)


def test_project_code_is_checked_when_typed(session):
    with pytest.raises(ValueError, match="project code may use only"):
        directory.create_project(session, "Mall", "R 18/x")
    project = directory.create_project(session, "Mall", "R18")
    with pytest.raises(ValueError, match="project code may use only"):
        directory.update_project(session, project, "Mall", "a b", "", "active", {})
    directory.update_project(session, project, "Mall", "R-19.1", "", "active", {})
    assert project.code == "R-19.1"
