"""Import and export of clients, contacts and projects as one Excel workbook.

The same layout is used both ways: export a workbook, edit it in Excel, import
it again. Rows are matched by name (client, project) or email (contact), so an
import adds new records and updates existing ones; it never deletes.
Nothing is imported unless every row is valid.
"""

from __future__ import annotations

import datetime as dt
import io
from dataclasses import dataclass, field

from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from secretary.db.models import Client, Contact, Project
from secretary.services import custom_fields, directory

LANGUAGE_CODES = ("", "en", "ar")
CLIENT_COLUMNS = ["Name", "Abbreviation", "Address", "Notes"]
CONTACT_COLUMNS = ["Client", "Name", "Email", "Role", "Language"]
PROJECT_COLUMNS = ["Client", "Name", "Code", "Status", "Notes"]
SHEETS = ("Clients", "Contacts", "Projects")
MAX_BYTES = 10 * 1024 * 1024


@dataclass
class ImportReport:
    created: dict[str, int] = field(default_factory=lambda: dict.fromkeys(SHEETS, 0))
    updated: dict[str, int] = field(default_factory=lambda: dict.fromkeys(SHEETS, 0))
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> str:
        parts = []
        for sheet in SHEETS:
            if self.created[sheet] or self.updated[sheet]:
                parts.append(
                    f"{sheet.lower()}: {self.created[sheet]} added, "
                    f"{self.updated[sheet]} updated"
                )
        return "; ".join(parts) or "nothing to import"


# ---- export -----------------------------------------------------------------


def _write(sheet, header: list[str], rows: list[list]) -> None:
    sheet.append(header)
    for row in rows:
        sheet.append(row)
    for index, title in enumerate(header, start=1):
        letter = sheet.cell(row=1, column=index).column_letter
        width = max([len(str(title))] + [len(str(r[index - 1])) for r in rows])
        sheet.column_dimensions[letter].width = min(max(width + 2, 12), 50)
    sheet.freeze_panes = "A2"


def export_workbook(session: Session) -> bytes:
    """Every active client, contact and project, ready to edit and re-import."""
    definitions = custom_fields.list_definitions(session, "project")
    book = Workbook()
    clients = directory.list_clients(session)
    _write(
        book.active,
        CLIENT_COLUMNS,
        [[c.name, c.abbreviation, c.address, c.notes] for c in clients],
    )
    book.active.title = "Clients"
    contact_rows, project_rows = [], []
    for client in clients:
        for c in directory.list_contacts(session, client):
            contact_rows.append([client.name, c.name, c.email, c.role, c.language])
        for p in directory.list_projects(session, client):
            project_rows.append(
                [client.name, p.name, p.code, p.status, p.notes]
                + [str(p.custom_values.get(d.key, "")) for d in definitions]
            )
    _write(book.create_sheet("Contacts"), CONTACT_COLUMNS, contact_rows)
    _write(
        book.create_sheet("Projects"),
        PROJECT_COLUMNS + [d.label for d in definitions],
        project_rows,
    )
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


# ---- import -----------------------------------------------------------------


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _rows(book, sheet_name: str, required: list[str], errors: list[str]):
    """Yield (row number, {column: text}) for the non-empty rows of a sheet."""
    if sheet_name not in book.sheetnames:
        return
    sheet = book[sheet_name]
    lines = sheet.iter_rows(values_only=True)
    header = [_cell(h) for h in next(lines, ())]
    missing = [c for c in required if c not in header]
    if missing:
        errors.append(f"{sheet_name}: missing column(s) {', '.join(missing)}.")
        return
    for number, line in enumerate(lines, start=2):
        values = {h: _cell(v) for h, v in zip(header, line, strict=False) if h}
        if any(values.values()):
            yield number, values


def _client_by_name(session: Session, name: str) -> Client | None:
    row_id = directory.find_duplicate(session, Client.name, name)
    return session.get(Client, row_id) if row_id else None


def _contact_by_email(session: Session, client: Client, email: str):
    return session.scalar(
        select(Contact).where(
            Contact.client_id == client.id, func.lower(Contact.email) == email.lower()
        )
    )


def _project_by_name(session: Session, client: Client, name: str):
    row_id = directory.find_duplicate(
        session, Project.name, name, Project.client_id == client.id
    )
    return session.get(Project, row_id) if row_id else None


def _import_clients(session, book, report: ImportReport) -> None:
    for number, row in _rows(book, "Clients", ["Name"], report.errors):
        try:
            client = _client_by_name(session, row["Name"])
            args = (row.get("Abbreviation", ""), row.get("Notes", ""))
            address = row.get("Address", "")
            if client:
                directory.update_client(
                    session, client, row["Name"], *args, address=address
                )
                report.updated["Clients"] += 1
            else:
                directory.create_client(session, row["Name"], *args, address=address)
                report.created["Clients"] += 1
        except ValueError as e:
            report.errors.append(f"Clients row {number}: {e}")


def _import_contacts(session, book, report: ImportReport) -> None:
    required = ["Client", "Name", "Email"]
    for number, row in _rows(book, "Contacts", required, report.errors):
        try:
            client = _client_by_name(session, row["Client"])
            if client is None:
                raise ValueError(f"unknown client '{row['Client']}'.")
            language = row.get("Language", "").lower()
            if language not in LANGUAGE_CODES:
                raise ValueError("Language must be empty, en or ar.")
            role = row.get("Role", "")
            existing = _contact_by_email(session, client, row["Email"])
            if existing:
                directory.update_contact(
                    session, existing, row["Name"], row["Email"], role, language
                )
                report.updated["Contacts"] += 1
            else:
                directory.create_contact(
                    session, client, row["Name"], row["Email"], role, language
                )
                report.created["Contacts"] += 1
        except ValueError as e:
            report.errors.append(f"Contacts row {number}: {e}")


def _import_projects(session, book, definitions, report: ImportReport) -> None:
    for number, row in _rows(book, "Projects", ["Client", "Name"], report.errors):
        try:
            client = _client_by_name(session, row["Client"])
            if client is None:
                raise ValueError(f"unknown client '{row['Client']}'.")
            status = row.get("Status", "").lower() or "active"
            if status not in directory.PROJECT_STATUSES:
                raise ValueError(
                    f"Status must be one of {', '.join(directory.PROJECT_STATUSES)}."
                )
            raw = {d.key: row[d.label] for d in definitions if d.label in row}
            code, notes = row.get("Code", ""), row.get("Notes", "")
            existing = _project_by_name(session, client, row["Name"])
            if existing:
                values = {**existing.custom_values, **raw}
                directory.update_project(
                    session, existing, row["Name"], code, notes, status, values
                )
                report.updated["Projects"] += 1
            else:
                project = directory.create_project(
                    session, client, row["Name"], code, notes, raw
                )
                project.status = status
                report.created["Projects"] += 1
        except ValueError as e:
            report.errors.append(f"Projects row {number}: {e}")


def import_workbook(session: Session, content: bytes) -> ImportReport:
    """Add and update records from an Excel file. If any row is invalid,
    nothing at all is changed and the report lists every problem."""
    report = ImportReport()
    if len(content) > MAX_BYTES:
        report.errors.append("That file is too large (the limit is 10 MB).")
        return report
    try:
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - openpyxl raises several error types
        report.errors.append("That file is not a valid Excel (.xlsx) workbook.")
        return report
    if not any(name in book.sheetnames for name in SHEETS):
        report.errors.append("The workbook has no Clients, Contacts or Projects sheet.")
        return report
    definitions = custom_fields.list_definitions(session, "project")
    savepoint = session.begin_nested()
    _import_clients(session, book, report)
    _import_contacts(session, book, report)
    _import_projects(session, book, definitions, report)
    if report.errors:
        savepoint.rollback()
    else:
        savepoint.commit()
    return report
