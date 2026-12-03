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
    with pytest.raises(ValueError, match="already has a contact"):
        directory.create_contact(session, client, "Sam2", "SAM@a.com")


def test_same_email_allowed_under_different_clients(session):
    a = directory.create_client(session, "A")
    b = directory.create_client(session, "B")
    directory.create_contact(session, a, "Sam", "sam@x.com")
    directory.create_contact(session, b, "Sam", "sam@x.com")


def test_contact_update_keeps_own_email(session):
    client = directory.create_client(session, "A")
    contact = directory.create_contact(session, client, "Sam", "sam@x.com")
    directory.update_contact(session, contact, "Samuel", "sam@x.com", "Mgr", "ar")
    assert (contact.name, contact.language) == ("Samuel", "ar")


def test_projects_unique_per_client(session):
    a = directory.create_client(session, "A")
    b = directory.create_client(session, "B")
    directory.create_project(session, a, "Tower")
    directory.create_project(session, b, "Tower")  # other client: fine
    with pytest.raises(ValueError, match="already has a project"):
        directory.create_project(session, a, "tower")


def test_project_update_and_status(session):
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
