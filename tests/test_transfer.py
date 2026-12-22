"""Deleting records, and Excel import/export of the directory."""

import datetime as dt
import io

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select

from secretary.db.models import Authority, Client, Document, Project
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


def test_unused_client_is_deleted_but_its_authorities_and_projects_stay(session):
    client = directory.create_client(session, "Acme")
    authority = directory.create_authority(session, "SEWA")
    directory.set_links(authority, clients=[client])
    directory.create_project(session, client, "Tower", "R18")
    directory.delete_client(session, client)
    session.expire_all()
    assert session.scalar(select(func.count()).select_from(Client)) == 0
    for model in (Authority, Project):
        assert session.scalar(select(func.count()).select_from(model)) == 1
    assert session.scalars(select(Authority)).one().clients == []


def test_client_and_project_with_sent_letters_cannot_be_deleted(session):
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, client, "Tower", "R18")
    _sent(session, client, project)
    with pytest.raises(ValueError, match="Archive it instead"):
        directory.delete_client(session, client)
    with pytest.raises(ValueError, match="Archive it instead"):
        directory.delete_project(session, project)
    assert session.get(Project, project.id) is not None


# ---- export and import --------------------------------------------------------------


def test_export_has_the_authority_sheets_and_no_contacts_sheet(session):
    authority = directory.create_authority(session, "SEWA", "PO Box 1")
    directory.create_contact(session, authority, "Plan Drawer", "Sam", "sam@x.com")
    out = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    assert out.sheetnames == [
        "Clients",
        "Projects",
        "Authorities",
        "Authority contacts",
        "Message types",
    ]
    assert [c.value for c in out["Authorities"][1]] == [
        "Name",
        "Address",
        "Clients",
        "Projects",
    ]
    assert [c.value for c in out["Authority contacts"][1]] == [
        "Authority",
        "Name",
        "Title",
        "Email",
    ]
    assert [c.value for c in out["Authority contacts"][2]] == [
        "SEWA",
        "Sam",
        "Plan Drawer",
        "sam@x.com",
    ]


def test_export_then_import_into_an_empty_database_round_trips(session):
    custom_fields.create_definition(session, "project", "PO Number", "text")
    client = directory.create_client(session, "Acme", "ACME", "n", "Dubai\nUAE")
    project = directory.create_project(
        session, client, "Tower", "R18", "", {"po_number": "7"}
    )
    authority = directory.create_authority(session, "SEWA", "PO Box 1\nSharjah")
    directory.set_links(authority, clients=[client], projects=[project])
    directory.create_contact(session, authority, "Plan Drawer", "", "")
    directory.create_contact(session, authority, "Engineer", "Sam", "sam@x.com")
    data = transfer.export_workbook(session)

    for model in (Authority, Project, Client):
        for row in session.scalars(select(model)):
            session.delete(row)
    session.flush()
    report = transfer.import_workbook(session, data)
    assert report.ok and not report.skipped, (report.errors, report.skipped)
    assert report.created == {
        "Clients": 1,
        "Projects": 1,
        "Authorities": 1,
        "Authority contacts": 2,
        "Message types": 0,
    }
    client = session.scalars(select(Client)).one()
    assert (client.abbreviation, client.address) == ("ACME", "Dubai\nUAE")
    authority = session.scalars(select(Authority)).one()
    assert authority.address == "PO Box 1\nSharjah"
    assert [c.name for c in authority.clients] == ["Acme"]
    assert [p.name for p in authority.projects] == ["Tower"]
    assert [(c.title, c.name, c.email) for c in authority.contacts] == [
        ("Plan Drawer", "", ""),
        ("Engineer", "Sam", "sam@x.com"),
    ]
    project = session.scalars(select(Project)).one()
    assert (project.code, project.custom_values["po_number"]) == ("R18", "7")


def test_import_updates_existing_rows_and_adds_new_ones(session):
    client = directory.create_client(session, "Acme", "ACME")
    authority = directory.create_authority(session, "SEWA", "Old address")
    directory.create_contact(session, authority, "Engineer", "Sam", "old@x.com")
    data = _book(
        Clients=[["Name", "Abbreviation"], ["acme", "AC"], ["Beta", "BETA"]],
        Authorities=[
            ["Name", "Address", "Clients"],
            ["sewa", "New address", "Acme"],
            ["DEWA", "", "Beta; Acme"],
        ],
        **{
            "Authority contacts": [
                ["Authority", "Name", "Title", "Email"],
                ["SEWA", "SAM", "engineer", "NEW@x.com"],
                ["DEWA", "Lee", "Clerk", ""],
            ]
        },
        Projects=[["Name", "Code", "Clients"], ["Mall", "B1", "Beta"]],
    )
    report = transfer.import_workbook(session, data)
    assert report.ok and not report.skipped, (report.errors, report.skipped)
    assert report.created == {
        "Clients": 1,
        "Projects": 1,
        "Authorities": 1,
        "Authority contacts": 1,
        "Message types": 0,
    }
    assert report.updated == {
        "Clients": 1,
        "Projects": 0,
        "Authorities": 1,
        "Authority contacts": 1,
        "Message types": 0,
    }
    assert client.abbreviation == "AC"
    assert (authority.name, authority.address) == ("sewa", "New address")
    (sam,) = authority.contacts
    assert (sam.name, sam.title, sam.email) == ("Sam", "Engineer", "new@x.com")
    dewa = next(a for a in directory.list_authorities(session) if a.name == "DEWA")
    assert sorted(c.name for c in dewa.clients) == ["Beta", "acme"]
    assert [(c.title, c.name) for c in dewa.contacts] == [("Clerk", "Lee")]
    (mall,) = directory.list_projects(session)
    assert [c.name for c in mall.clients] == ["Beta"]


def test_one_bad_authority_row_imports_nothing_and_lists_every_problem(session):
    data = _book(
        Clients=[["Name"], ["Good Co"]],
        Authorities=[
            ["Name", "Clients"],
            ["", "Good Co"],
            ["Sewa", "Nobody Ltd"],
        ],
    )
    report = transfer.import_workbook(session, data)
    assert not report.ok
    assert len(report.errors) == 2
    assert "Authorities row 2" in report.errors[0] and "required" in report.errors[0]
    assert "unknown client" in report.errors[1]
    assert session.scalar(select(func.count()).select_from(Client)) == 0


def test_bad_contact_rows_are_skipped_and_the_rest_is_imported(session):
    directory.create_authority(session, "SEWA")
    data = _book(
        **{
            "Authority contacts": [
                ["Authority", "Name", "Title", "Email"],
                ["SEWA", "Sam", "", "sam@x.com"],
                ["Nowhere", "Lee", "Clerk", ""],
                ["SEWA", "Ann", "Clerk", "not-an-email"],
                ["SEWA", "Ok", "Chief", "ok@x.com"],
            ]
        }
    )
    report = transfer.import_workbook(session, data)
    assert report.ok  # a skipped contact row does not refuse the import
    assert len(report.skipped) == 3
    assert "row 2: Title is required." in report.skipped[0]
    assert "row 3: unknown authority 'Nowhere'" in report.skipped[1]
    assert "row 4" in report.skipped[2] and "not a valid email" in report.skipped[2]
    assert report.created["Authority contacts"] == 1
    assert "3 contact row(s) skipped" in report.summary()
    (authority,) = directory.list_authorities(session)
    assert [c.title for c in authority.contacts] == ["Chief"]


def test_an_ambiguous_contact_row_is_skipped(session):
    authority = directory.create_authority(session, "SEWA")
    for _ in range(2):
        directory.create_contact(session, authority, "Clerk", "Ann")
    data = _book(
        **{
            "Authority contacts": [
                ["Authority", "Name", "Title", "Email"],
                ["SEWA", "Ann", "Clerk", "a@x.com"],
            ]
        }
    )
    report = transfer.import_workbook(session, data)
    assert "several contacts match" in report.skipped[0]
    assert [c.email for c in authority.contacts] == ["", ""]


def test_an_old_workbook_with_a_contacts_sheet_is_refused_and_changes_nothing(session):
    data = _book(
        Clients=[["Name"], ["Acme"]],
        Contacts=[["Name", "Email"], ["Sam", "sam@x.com"]],
    )
    report = transfer.import_workbook(session, data)
    assert report.errors == [transfer.OLD_FORMAT_MESSAGE]
    assert "Export a fresh workbook" in report.errors[0]
    assert session.scalar(select(func.count()).select_from(Client)) == 0


def test_links_survive_an_export_and_import_and_are_only_added(session):
    acme = directory.create_client(session, "Acme")
    tower = directory.create_project(session, acme, "Tower", "R1")
    loose = directory.create_project(session, None, "Loose", "R2")
    sewa = directory.create_authority(session, "SEWA")
    directory.set_links(sewa, clients=[acme], projects=[tower, loose])
    data = transfer.export_workbook(session)

    directory.set_links(sewa, clients=[], projects=[])  # unlink, then re-import
    directory.set_links(tower, clients=[])
    session.flush()
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    session.expire_all()
    assert [c.name for c in tower.clients] == ["Acme"]
    assert loose.clients == []
    assert sorted(p.name for p in sewa.projects) == ["Loose", "Tower"]
    assert [c.name for c in sewa.clients] == ["Acme"]

    # an import never removes a link that the sheet leaves out
    directory.set_links(loose, clients=[acme])
    again = _book(Projects=[["Name", "Clients"], ["Loose", ""]])
    assert transfer.import_workbook(session, again).ok
    assert [c.name for c in loose.clients] == ["Acme"]


def test_unknown_names_in_a_link_cell_are_reported(session):
    data = _book(Projects=[["Name", "Clients"], ["Tower", "Nobody"]])
    report = transfer.import_workbook(session, data)
    assert "unknown client 'Nobody'" in report.errors[0]
    assert directory.list_projects(session) == []


def test_message_types_import_export_one_row_per_language(session):
    data = _book(
        **{
            "Message types": [
                ["Name", "Language", "Subject", "Text", "Invoice"],
                ["NOC", "ar", "شهادة", "نص", ""],
                ["NOC", "en", "NOC", "Text en", ""],
                ["Invoice", "en", "Invoice", "Amount {{ amount }}", "yes"],
            ]
        }
    )
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert report.created["Message types"] == 2
    noc, invoice = (
        mts.list_message_types(session)[1],
        mts.list_message_types(session)[0],
    )
    assert {t.language: t.subject_template for t in noc.templates} == {
        "ar": "شهادة",
        "en": "NOC",
    }
    assert invoice.tracked_as_invoice

    again = transfer.import_workbook(session, transfer.export_workbook(session))
    assert again.ok, again.errors
    assert again.created["Message types"] == 0
    assert again.updated["Message types"] == 3  # one per row, same two types
    assert len(mts.list_message_types(session)) == 2


def test_message_type_with_a_bad_placeholder_imports_nothing(session):
    data = _book(
        **{
            "Message types": [
                ["Name", "Language", "Subject", "Text"],
                ["Bad", "en", "S", "{{ oops"],
            ]
        }
    )
    report = transfer.import_workbook(session, data)
    assert not report.ok and "Message types row 2" in report.errors[0]
    assert mts.list_message_types(session) == []


def test_bad_files_are_reported_not_raised(session):
    assert "not a valid Excel" in transfer.import_workbook(session, b"nope").errors[0]
    assert (
        "no Clients, Projects, Authorities"
        in transfer.import_workbook(session, _book(Other=[["x"]])).errors[0]
    )
    missing = transfer.import_workbook(session, _book(Clients=[["Company"], ["X"]]))
    assert "missing column" in missing.errors[0]


def test_blank_or_missing_cells_never_erase_stored_values(session):
    client = directory.create_client(
        session, "Acme", "ACME", notes="n", address="Sharjah"
    )
    project = directory.create_project(session, client, "Mall", "B1", "big", {})
    project.status = "closed"
    authority = directory.create_authority(session, "SEWA", "PO Box 1")
    contact = directory.create_contact(session, authority, "Eng", "Sam", "sam@x.com")
    session.flush()
    data = _book(
        Clients=[["Name", "Abbreviation"], ["Acme", "ACME"]],
        Projects=[["Name", "Clients"], ["Mall", "Acme"]],
        Authorities=[["Name", "Address"], ["SEWA", ""]],
        **{
            "Authority contacts": [
                ["Authority", "Name", "Title", "Email"],
                ["SEWA", "Sam", "Eng", ""],
            ]
        },
    )
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert (client.notes, client.address) == ("n", "Sharjah")
    assert (project.code, project.notes, project.status) == ("B1", "big", "closed")
    assert (authority.address, contact.email) == ("PO Box 1", "sam@x.com")


def test_blank_invoice_cell_keeps_invoice_tracking(session):
    mts.create_message_type(session, "Pay", "en", "", True)
    data = _book(
        **{
            "Message types": [
                ["Name", "Language", "Subject", "Text", "Invoice"],
                ["Pay", "ar", "s", "t", ""],
            ]
        }
    )
    assert transfer.import_workbook(session, data).ok
    (mt,) = mts.list_message_types(session)
    assert mt.tracked_as_invoice is True
    bad = _book(
        **{
            "Message types": [
                ["Name", "Language", "Subject", "Text", "Invoice"],
                ["Pay", "en", "s", "t", "maybe"],
            ]
        }
    )
    assert "yes, no or empty" in " ".join(transfer.import_workbook(session, bad).errors)


def test_export_survives_control_characters(session):
    directory.create_client(session, "Acme", notes="pasted\x0bfrom\x0cWord")
    out = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    assert out["Clients"]["D2"].value == "pastedfromWord"


def test_project_field_named_like_a_standard_column_does_not_clash(session):
    custom_fields.create_definition(session, "project", "Status", "text")
    project = directory.create_project(session, None, "Mall", "B1", "", {"status": "x"})
    session.flush()
    out = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    headers = [c.value for c in out["Projects"][1]]
    assert headers.count("Status") == 1 and "Status (field)" in headers
    assert transfer.import_workbook(session, transfer.export_workbook(session)).ok
    assert project.status == "active"
    assert project.custom_values["status"] == "x"


def test_semicolon_is_refused_in_client_and_project_names(session):
    with pytest.raises(ValueError, match="cannot contain ';'"):
        directory.create_client(session, "A; B")
    with pytest.raises(ValueError, match="cannot contain ';'"):
        directory.create_project(session, None, "A; B")


def test_blank_project_field_cell_keeps_the_stored_value(session):
    custom_fields.create_definition(session, "project", "PO number", "text")
    project = directory.create_project(
        session, None, "Mall", "B1", "", {"po_number": "77"}
    )
    session.flush()
    data = _book(Projects=[["Name", "PO number"], ["Mall", ""]])
    assert transfer.import_workbook(session, data).ok
    assert project.custom_values["po_number"] == "77"
