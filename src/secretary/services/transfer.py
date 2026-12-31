"""Import and export of projects, recipients and message types as one Excel
workbook.

The same layout is used both ways: export a workbook, edit it in Excel, import
it again. Rows are matched by name, so an import adds new records and updates
existing ones; it never deletes. Nothing is imported unless every row is valid.
Workbooks from older versions still import: their Authorities sheet is read as
Recipients, and their contact sheets are ignored.
"""

from __future__ import annotations

import datetime as dt
import io
import re
from dataclasses import dataclass, field

from openpyxl import Workbook, load_workbook
from sqlalchemy.orm import Session

from secretary.db.models import MessageType, Project, Recipient
from secretary.services import custom_fields, directory, documents
from secretary.services import message_types as mts

# Project-recipient links are written once, on Recipients. Several names in one
# cell are separated by ";".
RECIPIENT_COLUMNS = ["Name", "Address", "Engineer", "Projects"]
PROJECT_COLUMNS = [
    "Name",
    "Code",
    "Status",
    "Notes",
    *directory.PROJECT_DETAILS.values(),
]
# Headers of the project's three people in workbooks from before they were
# called by their role; still read on import.
OLD_PROJECT_HEADERS = {
    f"engineer{n}_{part}": f"Engineer {n} {part}"
    for n in directory.PROJECT_ROLES
    for part in ("name", "email")
}
MESSAGE_TYPE_COLUMNS = ["Name", "Language", "Subject", "Text", "Invoice", "Default CC"]
SHEETS = ("Projects", "Recipients", "Message types")
# Sheet names of older workbooks. The recipients were called authorities; the
# contacts are no longer kept.
OLD_RECIPIENT_SHEET = "Authorities"
OLD_CONTACT_SHEETS = ("Contacts", "Authority contacts")
OLD_CONTACTS_NOTE = "Contacts are no longer kept: the contacts sheet was ignored."
OLD_CLIENTS_NOTE = (
    "Clients are no longer kept as separate records: the Clients sheet and "
    "Clients columns were ignored."
)
MAX_BYTES = 10 * 1024 * 1024


@dataclass
class ImportReport:
    created: dict[str, int] = field(default_factory=lambda: dict.fromkeys(SHEETS, 0))
    updated: dict[str, int] = field(default_factory=lambda: dict.fromkeys(SHEETS, 0))
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # things ignored on purpose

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
    # "Clients" is no longer a column, but old workbooks have it as a link column
    taken = {
        c.casefold()
        for c in [*PROJECT_COLUMNS, *OLD_PROJECT_HEADERS.values(), "Clients"]
    }
    label = definition.label
    return f"{label} (field)" if label.casefold() in taken else label


def export_workbook(session: Session) -> bytes:
    """Every active project and recipient, ready to edit and re-import."""
    definitions = custom_fields.list_definitions(session, "project")
    book = Workbook()
    join = "; ".join
    recipient_rows = [
        [r.name, r.address, r.engineer, join(x.name for x in r.projects)]
        for r in directory.list_recipients(session)
    ]
    project_rows = [
        [p.name, p.code, p.status, p.notes]
        + [getattr(p, column) for column in directory.PROJECT_DETAILS]
        + [str(p.custom_values.get(d.key, "")) for d in definitions]
        for p in directory.list_projects(session)
    ]
    projects_sheet = book.active
    projects_sheet.title = "Projects"
    _write(
        projects_sheet,
        PROJECT_COLUMNS + [field_header(d) for d in definitions],
        project_rows,
    )
    _write(book.create_sheet("Recipients"), RECIPIENT_COLUMNS, recipient_rows)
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


def _recipient_by_name(session: Session, name: str) -> Recipient | None:
    row_id = directory.find_duplicate(session, Recipient.name, name)
    return session.get(Recipient, row_id) if row_id else None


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


def _project_details(row: dict) -> dict[str, str]:
    """The client and people cells of a Projects row, by column. A blank or
    missing cell keeps the stored value; a header from an older workbook is
    used when the new one is empty."""
    details = {}
    for column, label in directory.PROJECT_DETAILS.items():
        text = row.get(label, "") or row.get(OLD_PROJECT_HEADERS.get(column, ""), "")
        if text:
            details[column] = text
    return details


def _import_projects(session, book, definitions, report: ImportReport) -> None:
    for number, row in _rows(book, "Projects", ["Name"], report.errors):
        try:
            status = row.get("Status", "").lower()
            if status and status not in directory.PROJECT_STATUSES:
                raise ValueError(
                    f"Status must be one of {', '.join(directory.PROJECT_STATUSES)}."
                )
            raw = {
                d.key: row[field_header(d)]
                for d in definitions
                if row.get(field_header(d), "")  # a blank cell keeps the value
            }
            details = _project_details(row)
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
                    session, row["Name"], code, notes, raw, details
                )
                project.status = status or "active"
                report.created["Projects"] += 1
        except ValueError as e:
            report.errors.append(f"Projects row {number}: {e}")


def _import_recipients(session, book, report: ImportReport) -> None:
    """Reads the old Authorities sheet and then the Recipients sheet, so when a
    workbook has both, the Recipients sheet wins."""
    for sheet_name in (OLD_RECIPIENT_SHEET, "Recipients"):
        for number, row in _rows(book, sheet_name, ["Name"], report.errors):
            try:
                _import_recipient_row(session, row, report)
            except ValueError as e:
                report.errors.append(f"{sheet_name} row {number}: {e}")


def _import_recipient_row(session, row: dict, report: ImportReport) -> None:
    projects = _linked(
        row, "Projects", lambda n: _project_by_name(session, n), "project"
    )
    address, engineer = row.get("Address", ""), row.get("Engineer", "")
    existing = _recipient_by_name(session, row["Name"])
    if existing:
        # an empty cell never erases what is stored
        directory.update_recipient(
            session,
            existing,
            row["Name"],
            address or existing.address,
            engineer or existing.engineer,
        )
        recipient = existing
        report.updated["Recipients"] += 1
    else:
        recipient = directory.create_recipient(session, row["Name"], address, engineer)
        report.created["Recipients"] += 1
    _add_links(recipient, projects=projects)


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


def _has_old_clients(book) -> bool:
    """True for a workbook from before clients were removed: it has a Clients
    sheet, or a Clients link column on Projects or Authorities."""
    if "Clients" in book.sheetnames:
        return True
    for name in ("Projects", OLD_RECIPIENT_SHEET):
        if name in book.sheetnames:
            header = next(book[name].iter_rows(values_only=True), ())
            if any(_cell(h).casefold() == "clients" for h in header):
                return True
    return False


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
    has_old_clients = _has_old_clients(book)
    has_old_contacts = any(name in book.sheetnames for name in OLD_CONTACT_SHEETS)
    known = (*SHEETS, OLD_RECIPIENT_SHEET)
    if not (has_old_clients or has_old_contacts) and not any(
        name in book.sheetnames for name in known
    ):
        report.errors.append(
            "The workbook has no Projects, Recipients or Message types sheet."
        )
        return report
    if has_old_clients:
        report.notes.append(OLD_CLIENTS_NOTE)
    if has_old_contacts:
        report.notes.append(OLD_CONTACTS_NOTE)
    definitions = custom_fields.list_definitions(session, "project")
    savepoint = session.begin_nested()
    _import_projects(session, book, definitions, report)
    _import_recipients(session, book, report)
    _import_message_types(session, book, report)
    if report.errors:
        savepoint.rollback()
    else:
        savepoint.commit()
    return report
