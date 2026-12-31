"""Deleting records, and Excel import/export of the directory."""

import datetime as dt
import io

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select

from secretary.db.models import Document, Project, Recipient
from secretary.services import custom_fields, directory, transfer
from secretary.services import message_types as mts


def _sent(session, project):
    mt = mts.create_message_type(session, "NOC", "en")
    session.add(
        Document(
            ref="SRM/R18/001",
            message_type_id=mt.id,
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


def test_project_with_sent_letters_cannot_be_deleted(session):
    project = directory.create_project(session, "Tower", "R18")
    _sent(session, project)
    with pytest.raises(ValueError, match="Archive it instead"):
        directory.delete_project(session, project)
    assert session.get(Project, project.id) is not None


# ---- export and import --------------------------------------------------------------


def test_export_has_the_recipient_sheet_and_no_clients_or_contacts_sheet(session):
    directory.create_recipient(session, "SEWA", "PO Box 1")
    out = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    assert out.sheetnames == ["Projects", "Recipients", "Message types"]
    assert [c.value for c in out["Recipients"][1]] == [
        "Name",
        "Address",
        "Engineer",
        "Projects",
    ]
    assert [c.value for c in out["Projects"][1]][:4] == [
        "Name",
        "Code",
        "Status",
        "Notes",
    ]
    assert "Clients" not in [c.value for c in out["Projects"][1]]


def test_export_then_import_into_an_empty_database_round_trips(session):
    custom_fields.create_definition(session, "project", "PO Number", "text")
    project = directory.create_project(
        session,
        "Tower",
        "R18",
        "",
        {"po_number": "7"},
        {"client_name": "Acme"},
    )
    recipient = directory.create_recipient(session, "SEWA", "PO Box 1\nSharjah")
    directory.set_links(recipient, projects=[project])
    data = transfer.export_workbook(session)

    for model in (Recipient, Project):
        for row in session.scalars(select(model)):
            session.delete(row)
    session.flush()
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert report.notes == []
    assert report.created == {"Projects": 1, "Recipients": 1, "Message types": 0}
    recipient = session.scalars(select(Recipient)).one()
    assert recipient.address == "PO Box 1\nSharjah"
    assert [p.name for p in recipient.projects] == ["Tower"]
    project = session.scalars(select(Project)).one()
    assert (project.code, project.custom_values["po_number"]) == ("R18", "7")
    assert project.client_name == "Acme"


def test_import_updates_existing_rows_and_adds_new_ones(session):
    recipient = directory.create_recipient(session, "SEWA", "Old address")
    data = _book(
        Recipients=[
            ["Name", "Address", "Projects"],
            ["sewa", "New address", ""],
            ["DEWA", "", "Mall"],
        ],
        Projects=[["Name", "Code", "Client"], ["Mall", "B1", "Beta"]],
    )
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert report.created == {"Projects": 1, "Recipients": 1, "Message types": 0}
    assert report.updated == {"Projects": 0, "Recipients": 1, "Message types": 0}
    assert (recipient.name, recipient.address) == ("sewa", "New address")
    (mall,) = directory.list_projects(session)
    assert (mall.client_name, [r.name for r in mall.recipients]) == ("Beta", ["DEWA"])


def test_one_bad_recipient_row_imports_nothing_and_lists_every_problem(session):
    data = _book(
        Recipients=[
            ["Name", "Projects"],
            ["", "Tower"],
            ["Sewa", "Nobody Ltd"],
        ],
        Projects=[["Name"], ["Tower"]],
    )
    report = transfer.import_workbook(session, data)
    assert not report.ok
    assert len(report.errors) == 2
    assert "Recipients row 2" in report.errors[0] and "required" in report.errors[0]
    assert "unknown project 'Nobody Ltd'" in report.errors[1]
    assert session.scalar(select(func.count()).select_from(Project)) == 0


def test_an_old_authorities_sheet_is_read_as_recipients(session):
    data = _book(
        Authorities=[
            ["Name", "Address", "Projects"],
            ["هيئة الكهرباء", "دبي", "Tower"],
            ["", "", ""],
            ["SEWA", "PO Box 1", ""],
        ],
        Projects=[["Name"], ["Tower"]],
    )
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert report.created["Recipients"] == 2
    assert report.notes == []
    names = {r.name: r for r in directory.list_recipients(session)}
    assert set(names) == {"هيئة الكهرباء", "SEWA"}
    assert [p.name for p in names["هيئة الكهرباء"].projects] == ["Tower"]


def test_errors_name_the_sheet_that_is_in_the_file(session):
    old = transfer.import_workbook(
        session, _book(Authorities=[["Name", "Address"], ["", "x"]])
    )
    assert old.errors == ["Authorities row 2: Recipient name is required."]
    bad = transfer.import_workbook(
        session, _book(Authorities=[["Name", "Projects"], ["X", "Nobody"]])
    )
    assert bad.errors[0].startswith("Authorities row 2:")
    missing = transfer.import_workbook(session, _book(Authorities=[["Address"], ["x"]]))
    assert missing.errors == ["Authorities: missing column(s) Name."]


def test_with_both_sheets_both_are_read_and_recipients_wins(session):
    data = _book(
        Authorities=[["Name", "Address"], ["SEWA", "old"], ["Only Old", "x"]],
        Recipients=[["Name", "Address"], ["SEWA", "new"], ["Only New", "y"]],
    )
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert report.created["Recipients"] == 3
    assert report.updated["Recipients"] == 1
    addresses = {r.name: r.address for r in directory.list_recipients(session)}
    assert addresses == {"SEWA": "new", "Only Old": "x", "Only New": "y"}


@pytest.mark.parametrize("sheet", ["Contacts", "Authority contacts"])
def test_a_contacts_sheet_is_ignored_with_one_note(session, sheet):
    data = _book(
        Projects=[["Name"], ["Tower"]],
        **{sheet: [["Authority", "Name", "Title", "Email"], ["SEWA", "Sam", "x", ""]]},
    )
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert report.notes == [transfer.OLD_CONTACTS_NOTE]
    assert report.created["Projects"] == 1


def test_both_old_contact_sheets_give_one_note(session):
    data = _book(
        Contacts=[["Name"], ["Sam"]],
        **{"Authority contacts": [["Authority"], ["SEWA"]]},
    )
    report = transfer.import_workbook(session, data)
    assert report.ok
    assert report.notes == [transfer.OLD_CONTACTS_NOTE]
    assert report.summary() == "nothing to import"


def test_an_old_clients_sheet_with_authorities_still_notes_the_clients(session):
    data = _book(
        Clients=[["Name"], ["Acme"]],
        Authorities=[["Name"], ["SEWA"]],
    )
    report = transfer.import_workbook(session, data)
    assert report.ok
    assert report.notes == [transfer.OLD_CLIENTS_NOTE]
    assert [r.name for r in directory.list_recipients(session)] == ["SEWA"]


def test_links_survive_an_export_and_import_and_are_only_added(session):
    tower = directory.create_project(session, "Tower", "R1")
    loose = directory.create_project(session, "Loose", "R2")
    sewa = directory.create_recipient(session, "SEWA")
    directory.set_links(sewa, projects=[tower, loose])
    data = transfer.export_workbook(session)

    directory.set_links(sewa, projects=[])  # unlink, then re-import
    session.flush()
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    session.expire_all()
    assert sorted(p.name for p in sewa.projects) == ["Loose", "Tower"]

    # an import never removes a link that the sheet leaves out
    again = _book(Recipients=[["Name", "Projects"], ["SEWA", "Tower"]])
    assert transfer.import_workbook(session, again).ok
    assert sorted(p.name for p in sewa.projects) == ["Loose", "Tower"]


def test_unknown_names_in_a_link_cell_are_reported(session):
    data = _book(Recipients=[["Name", "Projects"], ["SEWA", "Nobody"]])
    report = transfer.import_workbook(session, data)
    assert "unknown project 'Nobody'" in report.errors[0]
    assert directory.list_recipients(session) == []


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
        "no Projects, Recipients or Message types"
        in transfer.import_workbook(session, _book(Other=[["x"]])).errors[0]
    )
    missing = transfer.import_workbook(session, _book(Projects=[["Company"], ["X"]]))
    assert "missing column" in missing.errors[0]


def test_blank_or_missing_cells_never_erase_stored_values(session):
    project = directory.create_project(
        session, "Mall", "B1", "big", {}, {"client_name": "Acme"}
    )
    project.status = "closed"
    recipient = directory.create_recipient(session, "SEWA", "PO Box 1")
    session.flush()
    data = _book(
        Projects=[["Name", "Client"], ["Mall", ""]],
        Recipients=[["Name", "Address"], ["SEWA", ""]],
    )
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    assert (project.code, project.notes, project.status) == ("B1", "big", "closed")
    assert project.client_name == "Acme"
    assert recipient.address == "PO Box 1"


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
    directory.create_project(session, "Mall", notes="pasted\x0bfrom\x0cWord")
    out = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    assert out["Projects"]["D2"].value == "pastedfromWord"


def test_a_field_labelled_authority_code_round_trips(session):
    custom_fields.create_definition(session, "project", "Authority code", "text")
    project = directory.create_project(
        session, "Mall", "B1", "", {"authority_code": "A-7"}
    )
    session.flush()
    data = transfer.export_workbook(session)
    out = load_workbook(io.BytesIO(data))
    assert "Authority code" in [c.value for c in out["Projects"][1]]
    project.custom_values = {"authority_code": "other"}
    assert transfer.import_workbook(session, data).ok
    assert project.custom_values["authority_code"] == "A-7"


def test_project_field_named_like_a_standard_column_does_not_clash(session):
    custom_fields.create_definition(session, "project", "Status", "text")
    project = directory.create_project(session, "Mall", "B1", "", {"status": "x"})
    session.flush()
    out = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    headers = [c.value for c in out["Projects"][1]]
    assert headers.count("Status") == 1 and "Status (field)" in headers
    assert transfer.import_workbook(session, transfer.export_workbook(session)).ok
    assert project.status == "active"
    assert project.custom_values["status"] == "x"


def test_semicolon_is_refused_in_project_names(session):
    with pytest.raises(ValueError, match="cannot contain ';'"):
        directory.create_project(session, "A; B")


def test_blank_project_field_cell_keeps_the_stored_value(session):
    custom_fields.create_definition(session, "project", "PO number", "text")
    project = directory.create_project(session, "Mall", "B1", "", {"po_number": "77"})
    session.flush()
    data = _book(Projects=[["Name", "PO number"], ["Mall", ""]])
    assert transfer.import_workbook(session, data).ok
    assert project.custom_values["po_number"] == "77"
