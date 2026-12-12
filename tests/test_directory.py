import pytest

from secretary.services import directory


def test_client_unique_name_case_insensitive(session):
    directory.create_client(session, "Acme Co", "acme")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_client(session, "ACME CO")


def test_client_abbreviation_uppercased_and_name_required(session):
    client = directory.create_client(session, " Acme ", " ac ")
    assert (client.name, client.abbreviation) == ("Acme", "AC")
    with pytest.raises(ValueError, match="required"):
        directory.create_client(session, "  ")


def test_archived_clients_hidden_by_default(session):
    a = directory.create_client(session, "A")
    directory.create_client(session, "B")
    directory.set_archived(session, a, True)
    assert [c.name for c in directory.list_clients(session)] == ["B"]
    assert len(directory.list_clients(session, include_archived=True)) == 2


def test_contact_email_validation_and_uniqueness(session):
    client = directory.create_client(session, "A")
    contact = directory.create_contact(session, client, "Sam", "Sam@A.com", "Engineer")
    assert contact.email == "sam@a.com"
    with pytest.raises(ValueError, match="valid email"):
        directory.create_contact(session, client, "Bad", "nope")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_contact(session, client, "Sam2", "SAM@a.com")


def test_an_email_is_one_contact_that_can_serve_several_clients(session):
    a = directory.create_client(session, "A")
    b = directory.create_client(session, "B")
    sam = directory.create_contact(session, a, "Sam", "sam@x.com")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_contact(session, b, "Sam", "sam@x.com")
    directory.set_links(sam, clients=[a, b])
    assert directory.list_contacts(session, a) == [sam]
    assert directory.list_contacts(session, b) == [sam]


def test_contact_update_keeps_own_email(session):
    client = directory.create_client(session, "A")
    contact = directory.create_contact(session, client, "Sam", "sam@x.com")
    directory.update_contact(session, contact, "Samuel", "sam@x.com", "Mgr", "ar")
    assert (contact.name, contact.language) == ("Samuel", "ar")


def test_project_names_are_unique(session):
    a = directory.create_client(session, "A")
    directory.create_project(session, a, "Tower")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_project(session, None, "tower")


def test_records_can_exist_without_links_and_be_linked_freely(session):
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, None, "Tower", "R1")
    contact = directory.create_contact(session, None, "Sam", "sam@x.com")
    assert directory.list_projects(session, client) == []
    assert directory.list_projects(session) == [project]
    directory.set_links(project, clients=[client], contacts=[contact])
    directory.set_links(client, contacts=[contact])
    assert directory.list_projects(session, client) == [project]
    assert contact.projects == [project] and contact.clients == [client]
    directory.set_links(project, clients=[])  # None would leave contacts as is
    assert project.clients == [] and project.contacts == [contact]
    assert directory.list_contacts(session, client) == [contact]


def test_project_update_and_status(session):
    from secretary.services import custom_fields

    custom_fields.create_definition(session, "project", "X", "number")
    client = directory.create_client(session, "A")
    project = directory.create_project(
        session, client, "Tower", custom_values={"x": "1"}
    )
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
    directory.create_client(session, "École")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_client(session, "école")
    directory.create_client(session, "شركة")
    with pytest.raises(ValueError, match="already exists"):
        directory.create_client(session, "شـركَة")  # tatweel and a vowel mark


def test_archived_name_still_blocks_and_says_so(session):
    c = directory.create_client(session, "Acme")
    directory.set_archived(session, c, True)
    with pytest.raises(ValueError, match="may be archived"):
        directory.create_client(session, "acme")


def test_database_clash_becomes_friendly_error(session):
    from secretary.db.models import Client

    directory.create_client(session, "Acme")
    session.add(Client(name="Acme"))  # bypasses the service check (a race)
    with pytest.raises(ValueError, match="already exists"):
        directory._flush(session, "already exists")
    session.rollback()


def test_archived_records_are_hidden_but_can_be_restored(session):
    c = directory.create_client(session, "Acme")
    p = directory.create_project(session, c, "Site")
    directory.set_archived(session, c, True)
    directory.set_archived(session, p, True)
    assert directory.list_clients(session) == []
    assert directory.list_projects(session, c) == []
    assert directory.list_projects(session, c, include_archived=True) == [p]
    directory.set_archived(session, p, False)
    assert directory.list_projects(session, c) == [p]


def test_project_custom_values_are_validated_in_the_service(session):
    from secretary.services import custom_fields

    custom_fields.create_definition(session, "project", "PO", "number", required=True)
    c = directory.create_client(session, "Acme")
    with pytest.raises(ValueError, match="must be a number"):
        directory.create_project(session, c, "A", custom_values={"po": "abc"})
    with pytest.raises(ValueError, match="required"):
        directory.create_project(session, c, "B")
    p = directory.create_project(session, c, "C", custom_values={"po": "12", "junk": 1})
    assert p.custom_values == {"po": "12"}


def test_length_limits_enforced(session):
    with pytest.raises(ValueError, match="at most"):
        directory.create_client(session, "x" * 201)


def test_failed_contact_update_leaves_object_untouched(session):
    c = directory.create_client(session, "Acme")
    k = directory.create_contact(session, c, "Ann", "ann@x.com")
    with pytest.raises(ValueError):
        directory.update_contact(session, k, "New Name", "bad", "", "")
    assert k.name == "Ann"


def test_deleting_a_client_only_removes_its_links(session):
    c = directory.create_client(session, "Acme")
    project = directory.create_project(session, c, "Site")
    contact = directory.create_contact(session, c, "Sam", "sam@x.com")
    directory.delete_client(session, c)
    session.expire_all()
    assert project.clients == [] and contact.clients == []
    assert directory.list_projects(session) == [project]


def test_latin_accents_are_distinct_but_arabic_marks_ignored(session):
    directory.create_client(session, "Cafe")
    directory.create_client(session, "Café")  # a different company


def test_name_of_only_marks_is_rejected(session):
    with pytest.raises(ValueError, match="required"):
        directory.create_client(session, "ـ")


@pytest.mark.parametrize("bad", ["a,b@x.com", "<a@x.com>", "a;b@x.com", "a@x.c,om"])
def test_emails_that_break_address_lists_are_invalid(bad):
    assert not directory.valid_email(bad)


def test_projects_can_be_moved_or_linked_to_other_clients_in_bulk(session):
    a = directory.create_client(session, "A")
    b = directory.create_client(session, "B")
    c = directory.create_client(session, "C")
    p1 = directory.create_project(session, a, "P1")
    p2 = directory.create_project(session, a, "P2")

    directory.link_projects_to_clients([p1, p2], [b], "add")
    assert sorted(x.name for x in p1.clients) == ["A", "B"]
    directory.link_projects_to_clients([p1, p2], [b], "add")  # no duplicates
    assert len(p1.clients) == 2

    directory.link_projects_to_clients([p1], [c], "replace")  # a move
    assert [x.name for x in p1.clients] == ["C"]
    assert sorted(x.name for x in p2.clients) == ["A", "B"]

    directory.link_projects_to_clients([p2], [a, c], "remove")
    assert [x.name for x in p2.clients] == ["B"]
    directory.link_projects_to_clients([p2], [], "replace")
    assert p2.clients == []

    with pytest.raises(ValueError, match="at least one client"):
        directory.link_projects_to_clients([p1], [], "add")
    with pytest.raises(ValueError, match="Unknown action"):
        directory.link_projects_to_clients([p1], [a], "swap")


def test_project_code_is_checked_when_typed(session):
    with pytest.raises(ValueError, match="project code may use only"):
        directory.create_project(session, None, "Mall", "R 18/x")
    project = directory.create_project(session, None, "Mall", "R18")
    with pytest.raises(ValueError, match="project code may use only"):
        directory.update_project(session, project, "Mall", "a b", "", "active", {})
    directory.update_project(session, project, "Mall", "R-19.1", "", "active", {})
    assert project.code == "R-19.1"
