"""Import and export of clients, projects, authorities and their contacts as one
Excel workbook.

The same layout is used both ways: export a workbook, edit it in Excel, import
it again. Rows are matched by name (client, project, authority) or by authority,
title and name (contact), so an import adds new records and updates existing
ones; it never deletes. Nothing is imported unless every row is valid, except
that a bad row on the Authority contacts sheet is skipped and reported.
"""

from __future__ import annotations

import datetime as dt
import io
import re
from dataclasses import dataclass, field

from openpyxl import Workbook, load_workbook
from sqlalchemy.orm import Session

from secretary.db.models import Authority, Client, MessageType, Project
from secretary.services import custom_fields, directory, documents
from secretary.services import message_types as mts

CLIENT_COLUMNS = ["Name", "Abbreviation", "Address", "Notes"]
# Links are written once: client-project on Projects, and client-authority and
# project-authority on Authorities. Several names in one cell are separated by ";".
AUTHORITY_COLUMNS = ["Name", "Address", "Clients", "Projects"]
AUTHORITY_CONTACT_COLUMNS = ["Authority", "Name", "Title", "Email"]
PROJECT_COLUMNS = [
    "Name",
    "Code",
    "Status",
    "Notes",
    "Clients",
    *directory.PROJECT_DETAILS.values(),
]
MESSAGE_TYPE_COLUMNS = ["Name", "Language", "Subject", "Text", "Invoice", "Default CC"]
SHEETS = ("Clients", "Projects", "Authorities", "Authority contacts", "Message types")
OLD_FORMAT_MESSAGE = (
    "This workbook has the old Contacts sheet. Export a fresh workbook from this "
    "page and copy your changes into it."
)
MAX_BYTES = 10 * 1024 * 1024


@dataclass
class ImportReport:
    created: dict[str, int] = field(default_factory=lambda: dict.fromkeys(SHEETS, 0))
    updated: dict[str, int] = field(default_factory=lambda: dict.fromkeys(SHEETS, 0))
    errors: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # contact rows left out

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
        if self.skipped:
            parts.append(f"{len(self.skipped)} contact row(s) skipped")
        return "; ".join(parts) or "nothing to import"


# ---- export -----------------------------------------------------------------


_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _clean(value):
    """Excel files cannot hold control characters (they sneak in when text is
    pasted from Word or a PDF); dropping them beats failing the whole export."""
    return _ILLEGAL.sub("", value) if isinstance(value, str) else value


def _write(sheet, header: list[str], rows: list[list]) -> None:
    sheet.append(header)
    rows = [[_clean(v) for v in row] for row in rows]
    for row in rows:
        sheet.append(row)
    for index, title in enumerate(header, start=1):
        letter = sheet.cell(row=1, column=index).column_letter
        width = max([len(str(title))] + [len(str(r[index - 1])) for r in rows])
        sheet.column_dimensions[letter].width = min(max(width + 2, 12), 50)
    sheet.freeze_panes = "A2"


def field_header(definition) -> str:
    """A project field's column title; never equal to a standard column."""
    taken = {c.casefold() for c in PROJECT_COLUMNS}
    label = definition.label
    return f"{label} (field)" if label.casefold() in taken else label


def export_workbook(session: Session) -> bytes:
    """Every active client, project, authority and contact, ready to edit and
    re-import."""
    definitions = custom_fields.list_definitions(session, "project")
    book = Workbook()
    clients = directory.list_clients(session)
    _write(
        book.active,
        CLIENT_COLUMNS,
        [[c.name, c.abbreviation, c.address, c.notes] for c in clients],
    )
    book.active.title = "Clients"
    join = "; ".join
    authorities = directory.list_authorities(session)
    authority_rows = [
        [
            a.name,
            a.address,
            join(x.name for x in a.clients),
            join(x.name for x in a.projects),
        ]
        for a in authorities
    ]
    contact_rows = [
        [a.name, c.name, c.title, c.email]
        for a in authorities
        for c in directory.list_contacts(session, a)
    ]
    project_rows = [
        [p.name, p.code, p.status, p.notes, join(x.name for x in p.clients)]
        + [getattr(p, column) for column in directory.PROJECT_DETAILS]
        + [str(p.custom_values.get(d.key, "")) for d in definitions]
        for p in directory.list_projects(session)
    ]
    _write(
        book.create_sheet("Projects"),
        PROJECT_COLUMNS + [field_header(d) for d in definitions],
        project_rows,
    )
    _write(book.create_sheet("Authorities"), AUTHORITY_COLUMNS, authority_rows)
    _write(
        book.create_sheet("Authority contacts"),
        AUTHORITY_CONTACT_COLUMNS,
        contact_rows,
    )
    type_rows = [
        [
            mt.name,
            t.language,
            t.subject_template,
            t.body_template,
            "yes" if mt.tracked_as_invoice else "",
            mt.default_cc,
        ]
        for mt in mts.list_message_types(session)
        for t in mt.templates
    ]
    _write(book.create_sheet("Message types"), MESSAGE_TYPE_COLUMNS, type_rows)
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


def _authority_by_name(session: Session, name: str) -> Authority | None:
    row_id = directory.find_duplicate(session, Authority.name, name)
    return session.get(Authority, row_id) if row_id else None


def _project_by_name(session: Session, name: str):
    row_id = directory.find_duplicate(session, Project.name, name)
    return session.get(Project, row_id) if row_id else None


def _linked(row: dict, column: str, finder, kind: str) -> list:
    """The records named in a link cell (names separated by ";")."""
    names = [n.strip() for n in row.get(column, "").split(";") if n.strip()]
    found = []
    for name in names:
        record = finder(name)
        if record is None:
            raise ValueError(f"unknown {kind} '{name}'.")
        found.append(record)
    return found


def _add_links(record, **links) -> None:
    """Add links without removing the ones that exist."""
    for kind, new in links.items():
        current = getattr(record, kind)
        directory.set_links(
            record, **{kind: [*current, *(r for r in new if r not in current)]}
        )


def _import_clients(session, book, report: ImportReport) -> None:
    for number, row in _rows(book, "Clients", ["Name"], report.errors):
        try:
            client = _client_by_name(session, row["Name"])
            abbreviation = row.get("Abbreviation", "")
            notes, address = row.get("Notes", ""), row.get("Address", "")
            if client:
                # an empty or missing cell never erases what is stored
                directory.update_client(
                    session,
                    client,
                    row["Name"],
                    abbreviation or client.abbreviation,
                    notes or client.notes,
                    address=address or client.address,
                )
                report.updated["Clients"] += 1
            else:
                directory.create_client(
                    session, row["Name"], abbreviation, notes, address=address
                )
                report.created["Clients"] += 1
        except ValueError as e:
            report.errors.append(f"Clients row {number}: {e}")


def _import_projects(session, book, definitions, report: ImportReport) -> None:
    for number, row in _rows(book, "Projects", ["Name"], report.errors):
        try:
            status = row.get("Status", "").lower()
            if status and status not in directory.PROJECT_STATUSES:
                raise ValueError(
                    f"Status must be one of {', '.join(directory.PROJECT_STATUSES)}."
                )
            clients = _linked(
                row, "Clients", lambda n: _client_by_name(session, n), "client"
            )
            raw = {
                d.key: row[field_header(d)]
                for d in definitions
                if row.get(field_header(d), "")  # a blank cell keeps the value
            }
            details = {
                column: row[label]
                for column, label in directory.PROJECT_DETAILS.items()
                if row.get(label, "")  # a blank or missing cell keeps the value
            }
            code, notes = row.get("Code", ""), row.get("Notes", "")
            existing = _project_by_name(session, row["Name"])
            if existing:
                values = {**existing.custom_values, **raw}
                directory.update_project(
                    session,
                    existing,
                    row["Name"],
                    code or existing.code,
                    notes or existing.notes,
                    status or existing.status,
                    values,
                    details,
                )
                project = existing
                report.updated["Projects"] += 1
            else:
                project = directory.create_project(
                    session, None, row["Name"], code, notes, raw, details
                )
                project.status = status or "active"
                report.created["Projects"] += 1
            _add_links(project, clients=clients)
        except ValueError as e:
            report.errors.append(f"Projects row {number}: {e}")


def _import_authorities(session, book, report: ImportReport) -> None:
    for number, row in _rows(book, "Authorities", ["Name"], report.errors):
        try:
            clients = _linked(
                row, "Clients", lambda n: _client_by_name(session, n), "client"
            )
            projects = _linked(
                row, "Projects", lambda n: _project_by_name(session, n), "project"
            )
            address = row.get("Address", "")
            existing = _authority_by_name(session, row["Name"])
            if existing:
                # an empty cell never erases what is stored
                directory.update_authority(
                    session, existing, row["Name"], address or existing.address
                )
                authority = existing
                report.updated["Authorities"] += 1
            else:
                authority = directory.create_authority(session, row["Name"], address)
                report.created["Authorities"] += 1
            _add_links(authority, clients=clients, projects=projects)
        except ValueError as e:
            report.errors.append(f"Authorities row {number}: {e}")


def _import_contact_row(session, row: dict) -> bool:
    """Add or update one contact; True when it was added."""
    authority = _authority_by_name(session, row["Authority"])
    if authority is None:
        raise ValueError(f"unknown authority '{row['Authority']}'.")
    title, name = row.get("Title", ""), row.get("Name", "")
    if not title:
        raise ValueError("Title is required.")
    wanted = (directory.same_key(title), directory.same_key(name))
    matches = [
        c
        for c in authority.contacts
        if (directory.same_key(c.title), directory.same_key(c.name)) == wanted
    ]
    if len(matches) > 1:
        raise ValueError("several contacts match; edit it in the program.")
    email = row.get("Email", "")
    if matches:
        contact = matches[0]  # an empty cell never erases the stored email
        directory.update_contact(
            session, contact, contact.title, contact.name, email or contact.email
        )
        return False
    directory.create_contact(session, authority, title, name, email)
    return True


def _import_authority_contacts(session, book, report: ImportReport) -> None:
    """A bad row is skipped and reported; the other rows are still imported."""
    required = ["Authority", "Title"]
    for number, row in _rows(book, "Authority contacts", required, report.errors):
        try:
            with session.begin_nested():
                created = _import_contact_row(session, row)
        except ValueError as e:
            report.skipped.append(f"Authority contacts row {number}: {e}")
        else:
            counts = report.created if created else report.updated
            counts["Authority contacts"] += 1


def _invoice_flag(text: str) -> bool | None:
    """yes/no from the Invoice column; an empty cell means "leave as it is"."""
    text = text.strip().lower()
    if not text:
        return None
    if text in ("yes", "y", "true", "1"):
        return True
    if text in ("no", "n", "false", "0"):
        return False
    raise ValueError("Invoice must be yes, no or empty.")


def _import_message_types(session, book, report: ImportReport) -> None:
    """One row per language; rows with the same name form one message type."""
    required = ["Name", "Language", "Subject", "Text"]
    for number, row in _rows(book, "Message types", required, report.errors):
        try:
            language = row["Language"].lower()
            if language not in mts.LANGUAGES:
                raise ValueError("Language must be en or ar.")
            existing_id = directory.find_duplicate(
                session, MessageType.name, row["Name"]
            )
            mt = session.get(MessageType, existing_id) if existing_id else None
            invoice = _invoice_flag(row.get("Invoice", ""))  # None = not stated
            if mt is None:
                invoice = bool(invoice)
                mt = mts.create_message_type(
                    session, row["Name"], language, "", invoice
                )
                report.created["Message types"] += 1
            else:
                if invoice is None:
                    invoice = mt.tracked_as_invoice
                report.updated["Message types"] += 1
            cc = row.get("Default CC", "") or mt.default_cc
            mts.update_message_type(session, mt, mt.name, cc, invoice)
            template = next((t for t in mt.templates if t.language == language), None)
            if template is None:
                template = mts.add_secondary_language(session, mt, language)
            mts.update_template_texts(session, template, row["Subject"], row["Text"])
        except (ValueError, documents.RenderError) as e:
            report.errors.append(f"Message types row {number}: {e}")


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
    if "Contacts" in book.sheetnames:
        report.errors.append(OLD_FORMAT_MESSAGE)
        return report
    if not any(name in book.sheetnames for name in SHEETS):
        report.errors.append(
            "The workbook has no Clients, Projects, Authorities, Authority "
            "contacts or Message types sheet."
        )
        return report
    definitions = custom_fields.list_definitions(session, "project")
    savepoint = session.begin_nested()
    _import_clients(session, book, report)
    _import_projects(session, book, definitions, report)
    _import_authorities(session, book, report)
    _import_authority_contacts(session, book, report)
    _import_message_types(session, book, report)
    if report.errors:
        savepoint.rollback()
    else:
        savepoint.commit()
    return report
