"""Deleting records, and Excel import/export of the directory."""

import datetime as dt
import io

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select

from secretary.db.models import Client, Contact, Document, Project
from secretary.services import custom_fields, directory, transfer
from secretary.services import message_types as mts


def _sent(session, client, project):
    mt = mts.create_message_type(session, "NOC", "en")
    session.add(
        Document(
            ref="SRM/R18/001",
            message_type_id=mt.id,
            client_id=client.id,
            project_id=project.id,
            language="en",
            doc_date=dt.date(2026, 12, 4),
        )
    )
    session.flush()


def _book(**sheets) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


# ---- delete ---------------------------------------------------------------------


def test_unused_client_is_deleted_with_its_contacts_and_projects(session):
    client = directory.create_client(session, "Acme")
    directory.create_contact(session, client, "Sam", "sam@x.com")
    directory.create_project(session, client, "Tower", "R18")
    directory.delete_client(session, client)
    for model in (Client, Contact, Project):
        assert session.scalar(select(func.count()).select_from(model)) == 0


def test_client_and_project_with_sent_letters_cannot_be_deleted(session):
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, client, "Tower", "R18")
    _sent(session, client, project)
    with pytest.raises(ValueError, match="Archive it instead"):
        directory.delete_client(session, client)
    with pytest.raises(ValueError, match="Archive it instead"):
        directory.delete_project(session, project)
    assert session.get(Project, project.id) is not None


def test_contact_can_always_be_deleted(session):
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, client, "Tower", "R18")
    contact = directory.create_contact(session, client, "Sam", "sam@x.com")
    _sent(session, client, project)
    directory.delete_contact(session, contact)
    assert directory.list_contacts(session, client, include_archived=True) == []


# ---- export and import --------------------------------------------------------------


def test_export_then_import_into_an_empty_database_round_trips(session):
    custom_fields.create_definition(session, "project", "PO Number", "text")
    client = directory.create_client(session, "Acme", "ACME", "n", "Dubai\nUAE")
    directory.create_contact(session, client, "Sam", "sam@x.com", "Engineer", "ar")
    directory.create_project(session, client, "Tower", "R18", "", {"po_number": "7"})
    data = transfer.export_workbook(session)
    sheets = load_workbook(io.BytesIO(data)).sheetnames
    assert sheets == ["Clients", "Contacts", "Projects"]

    for model in (Contact, Project, Client):
        for row in session.scalars(select(model)):
            session.delete(row)
    session.flush()
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert report.created == {"Clients": 1, "Contacts": 1, "Projects": 1}
    client = session.scalars(select(Client)).one()
    assert (client.abbreviation, client.address) == ("ACME", "Dubai\nUAE")
    contact = session.scalars(select(Contact)).one()
    assert (contact.email, contact.role, contact.language) == (
        "sam@x.com",
        "Engineer",
        "ar",
    )
    project = session.scalars(select(Project)).one()
    assert (project.code, project.custom_values["po_number"]) == ("R18", "7")


def test_import_updates_existing_rows_and_adds_new_ones(session):
    client = directory.create_client(session, "Acme", "ACME")
    directory.create_contact(session, client, "Sam", "sam@x.com", "Old role")
    data = _book(
        Clients=[["Name", "Abbreviation"], ["acme", "AC"], ["Beta", "BETA"]],
        Contacts=[
            ["Client", "Name", "Email", "Role"],
            ["Acme", "Sam Carter", "SAM@x.com", "Engineer"],
            ["Beta", "Lee", "lee@y.com", ""],
        ],
        Projects=[["Client", "Name", "Code"], ["Beta", "Mall", "B1"]],
    )
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert report.created == {"Clients": 1, "Contacts": 1, "Projects": 1}
    assert report.updated == {"Clients": 1, "Contacts": 1, "Projects": 0}
    assert client.abbreviation == "AC"
    sam = session.scalars(select(Contact).where(Contact.client_id == client.id)).one()
    assert (sam.name, sam.role) == ("Sam Carter", "Engineer")


def test_one_bad_row_imports_nothing_and_lists_every_problem(session):
    data = _book(
        Clients=[["Name"], ["Good Co"]],
        Contacts=[
            ["Client", "Name", "Email"],
            ["Good Co", "Sam", "not-an-email"],
            ["Nobody Ltd", "Lee", "lee@y.com"],
        ],
    )
    report = transfer.import_workbook(session, data)
    assert not report.ok
    assert len(report.errors) == 2
    assert "row 2" in report.errors[0] and "not a valid email" in report.errors[0]
    assert "unknown client" in report.errors[1]
    assert session.scalar(select(func.count()).select_from(Client)) == 0


def test_bad_files_are_reported_not_raised(session):
    assert "not a valid Excel" in transfer.import_workbook(session, b"nope").errors[0]
    assert (
        "no Clients"
        in transfer.import_workbook(session, _book(Other=[["x"]])).errors[0]
    )
    missing = transfer.import_workbook(session, _book(Clients=[["Company"], ["X"]]))
    assert "missing column" in missing.errors[0]
