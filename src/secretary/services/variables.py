"""The one list of every variable a letter, message or note can use.

The table on the Settings and Message types pages, its Excel file and every check
of "which names are allowed" read this list, so they cannot disagree."""

from __future__ import annotations

import io
from dataclasses import dataclass

from openpyxl import Workbook
from openpyxl.styles import Font

PLACES = ("letter", "subject", "text", "note")
PLACE_LABELS = {
    "letter": "Letter template",
    "subject": "Message subject",
    "text": "Message text",
    "note": "Email note",
}
YES, NO, INVOICE = "Yes", "No", "Invoice types only"


@dataclass(frozen=True)
class Variable:
    name: str  # "ref", "contact.title", ...
    description: str
    example: str
    letter: str = YES
    subject: str = YES
    text: str = YES
    note: str = YES


_INVOICE_ONLY = {"letter": INVOICE, "subject": INVOICE, "text": INVOICE, "note": NO}

VARIABLES: tuple[Variable, ...] = (
    Variable("ref", "Reference number of the letter", "SRM/R18/011"),
    Variable("date", "Date as 04/12/2026", "04/12/2026"),
    Variable(
        "date_long",
        "Date with the month in words (Arabic month names in Arabic letters)",
        "4 December 2026",
    ),
    Variable("date_iso", "Date as 2026-12-04", "2026-12-04"),
    Variable(
        "subject",
        "The subject line (empty inside the message subject itself)",
        "Completion of works",
    ),
    Variable(
        "body",
        "The letter text (empty inside the message subject and text)",
        "We are pleased to inform you that ...",
    ),
    Variable(
        "official",
        "True for an official letter (with stamp), false for an unofficial one. "
        "Use it as {% if official %} ... {% endif %} around the stamp",
        "True",
    ),
    Variable("client.name", "Client name", "Sample Client Co."),
    Variable("client.abbreviation", "Client short name", "SAMPLE"),
    Variable("client.address", "Client address (several lines)", "Sample City"),
    Variable("project.name", "Project name", "Sample Project"),
    Variable("project.code", "Project code", "SP-01"),
    Variable("project.notes", "Project notes", "Phase 2"),
    Variable(
        "project.client",
        "Client typed on the project (may be empty)",
        "Sample Client Co.",
    ),
    *(
        Variable(
            f"project.engineer{n}_{part}",
            f"Engineer {n}'s {part} (may be empty)",
            example,
        )
        for n, name in ((1, "Sam Carter"), (2, "Lee Hart"), (3, "Ana Cruz"))
        for part, example in (("name", name), ("email", f"engineer{n}@example.com"))
    ),
    Variable(
        "authority.name", "Authority the letter is addressed to", "Sample Authority"
    ),
    Variable(
        "authority.address",
        "Authority address (several lines)",
        "PO Box 1, Sample City",
    ),
    Variable("contact.title", "First chosen contact's title", "Plan Drawer"),
    Variable(
        "contact.name", "First chosen contact's name (may be empty)", "Sam Carter"
    ),
    Variable(
        "contact.email",
        "First chosen contact's email (may be empty)",
        "sam@example.com",
    ),
    Variable("contact.role", "Old name of contact.title (still works)", "Plan Drawer"),
    Variable(
        "contacts",
        "All chosen contacts, to loop over",
        "{% for c in contacts %}{{ c.title }}{% endfor %}",
    ),
    Variable(
        "recipient",
        "Ready-made recipient block: title - name, authority, address",
        "Plan Drawer - Sam Carter, Sample Authority, PO Box 1",
    ),
    Variable("amount", "Invoice amount", "1000", **_INVOICE_ONLY),
    Variable("due_date", "Invoice due date", "2026-12-31", **_INVOICE_ONLY),
)

INVOICE_NAMES = frozenset(v.name for v in VARIABLES if v.letter == INVOICE)
# project.<key> built-ins; a custom project field cannot use these keys.
PROJECT_KEYS = frozenset(
    v.name.removeprefix("project.") for v in VARIABLES if v.name.startswith("project.")
)


def _top(name: str) -> str:
    return name.split(".")[0]


# Names the program fills itself; custom message fields cannot reuse them.
BUILT_IN_NAMES = frozenset(_top(v.name) for v in VARIABLES) - INVOICE_NAMES


def allowed_names(place: str, invoice: bool) -> frozenset[str]:
    """Top-level names usable in `place`; `invoice` adds the invoice-only ones."""
    if place not in PLACES:
        raise ValueError(f"Unknown place: {place}")
    ok = (YES, INVOICE) if invoice else (YES,)
    return frozenset(_top(v.name) for v in VARIABLES if getattr(v, place) in ok)


def reference_rows(project_fields: list[tuple[str, str, str]]) -> list[dict]:
    """One row per variable, then one per custom project field given as
    (key, label, example)."""
    rows = [
        {
            "Variable": "{{ " + v.name + " }}",
            "What it prints": v.description,
            "Example": v.example,
            **{PLACE_LABELS[p]: getattr(v, p) for p in PLACES},
        }
        for v in VARIABLES
    ]
    for key, label, example in project_fields:
        if key in PROJECT_KEYS:  # the built-in value is the one a letter prints
            continue
        rows.append(
            {
                "Variable": "{{ project." + key + " }}",
                "What it prints": f"Project field: {label}",
                "Example": example,
                **{PLACE_LABELS[p]: YES for p in PLACES},
            }
        )
    return rows


def search(rows: list[dict], query: str) -> list[dict]:
    """The rows whose variable, description or example contains `query`."""
    query = query.strip().casefold()
    if not query:
        return rows
    return [
        r
        for r in rows
        if any(
            query in r[column].casefold()
            for column in ("Variable", "What it prints", "Example")
        )
    ]


def to_xlsx(rows: list[dict]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Variables"
    header = list(rows[0])
    sheet.append(header)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append([row[c] for c in header])
    for column, width in zip("ABCDEFG", (28, 60, 40, 16, 16, 16, 16), strict=True):
        sheet.column_dimensions[column].width = width
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()
