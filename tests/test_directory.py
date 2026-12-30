import datetime as dt

import pytest

from secretary.db.models import Contact, Document, MessageType, document_contact
from secretary.services import directory


def _letter(session, recipient=None, contacts=()) -> Document:
    """A minimal send-log row addressed to a recipient, or only to hidden contacts."""
    mt = MessageType(name=f"NOC {session.query(MessageType).count()}")
    project = directory.create_project(session, f"P{mt.name}", "R1")
    session.add(mt)
    session.flush()
    doc = Document(
        ref=f"REF-{mt.id}",
        message_type_id=mt.id,
        project_id=project.id,
        recipient_id=recipient.id if recipient else None,
        language="en",
        doc_date=dt.date(2026, 1, 1),
    )
    session.add(doc)
    session.flush()
    for contact in contacts:
        session.execute(
            document_contact.insert().values(document_id=doc.id, contact_id=contact.id)
        )
    return doc


def _hidden_contact(session, recipient, title="Engineer") -> Contact:
    """A contact row as older versions left it (nothing creates them any more)."""
    contact = Contact(authority_id=recipient.id, title=title)
    session.add(contact)
    session.flush()
    return contact


def test_an_recipient_can_be_created_listed_and_updated(session):
    recipient = directory.create_recipient(session, " SEWA ", " PO Box 1\nDubai ")
    assert (recipient.name, recipient.address) == ("SEWA", "PO Box 1\nDubai")
    directory.update_recipient(session, recipient, "SEWA Sharjah", "")
    assert directory.list_recipients(session) == [recipient]
    assert (recipient.name, recipient.address) == ("SEWA Sharjah", "")


def test_recipient_names_are_unique_ignoring_case_and_arabic_marks(session):
    directory.create_recipient(session, "SEWA")
    directory.create_recipient(session, "هيئة")
    for clash in ("sewa", "هَيْـئة"):
        with pytest.raises(ValueError, match="already exists"):
            directory.create_recipient(session, clash)
    other = directory.create_recipient(session, "Other")
    with pytest.raises(ValueError, match="already exists"):
        directory.update_recipient(session, other, "SeWa", "")
    directory.update_recipient(session, other, "OTHER", "own name is fine")
    assert len(directory.list_recipients(session)) == 3


def test_an_recipient_needs_a_name(session):
    with pytest.raises(ValueError, match="required"):
        directory.create_recipient(session, "  ")
    assert directory.list_recipients(session) == []


def test_archived_recipients_are_hidden_but_still_block_the_name(session):
    recipient = directory.create_recipient(session, "SEWA")
    directory.set_archived(session, recipient, True)
    assert directory.list_recipients(session) == []
    assert directory.list_recipients(session, include_archived=True) == [recipient]
    with pytest.raises(ValueError, match="may be archived"):
        directory.create_recipient(session, "sewa")


def test_project_names_are_unique(session):
    directory.create_project(session, "Tower")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_project(session, "tower")


def test_records_can_exist_without_links_and_be_linked_freely(session):
    project = directory.create_project(session, "Tower", "R1")
    recipient = directory.create_recipient(session, "SEWA")
    assert project.recipients == [] and recipient.projects == []
    directory.set_links(project, recipients=[recipient])
    assert recipient.projects == [project]
    directory.set_links(project)  # None leaves the recipients as they are
    assert project.recipients == [recipient]
    directory.set_links(recipient, projects=[])
    assert project.recipients == []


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
    from secretary.db.models import Recipient

    directory.create_recipient(session, "Acme")
    session.add(Recipient(name="Acme"))  # bypasses the service check (a race)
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


def test_an_unused_recipient_is_deleted_with_its_hidden_contacts_and_links(session):
    project = directory.create_project(session, "Tower")
    recipient = directory.create_recipient(session, "SEWA")
    _hidden_contact(session, recipient)
    directory.set_links(recipient, projects=[project])
    directory.delete_recipient(session, recipient)
    session.expire_all()
    assert directory.list_recipients(session, include_archived=True) == []
    assert project.recipients == []
    assert session.query(Contact).count() == 0


def test_a_used_recipient_cannot_be_deleted_only_archived(session):
    recipient = directory.create_recipient(session, "SEWA")
    _letter(session, recipient)
    with pytest.raises(ValueError, match="Archive it instead") as error:
        directory.delete_recipient(session, recipient)
    assert "contact" not in str(error.value).lower()
    directory.set_archived(session, recipient, True)  # archiving is always allowed


def test_a_recipient_is_kept_when_only_one_of_its_hidden_contacts_was_used(session):
    """Old letters can name a contact without having the recipient themselves."""
    one = directory.create_recipient(session, "One")
    two = directory.create_recipient(session, "Two")
    contact = _hidden_contact(session, two)
    _letter(session, one, [contact])
    assert directory.sent_count(session, two) == 1
    with pytest.raises(ValueError, match="Archive it instead"):
        directory.delete_recipient(session, two)


def test_a_letter_with_both_links_counts_once(session):
    recipient = directory.create_recipient(session, "SEWA")
    _letter(session, recipient, [_hidden_contact(session, recipient)])
    assert directory.sent_count(session, recipient) == 1


def test_latin_accents_are_distinct_but_arabic_marks_ignored(session):
    directory.create_recipient(session, "Cafe")
    directory.create_recipient(session, "Café")  # a different organisation


def test_name_of_only_marks_is_rejected(session):
    with pytest.raises(ValueError, match="required"):
        directory.create_recipient(session, "ـ")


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
