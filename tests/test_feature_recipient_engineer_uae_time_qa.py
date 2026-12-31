"""QA tests for "recipient engineer, UAE time, simpler New dialogs"
(docs/features/recipient-engineer-uae-time/requirements.md).

Written from the requirements, independent of the developer's own tests. No
Microsoft Word is needed: letters are HTML with a fake PDF engine.
"""

import datetime as dt
import io
import re
from pathlib import Path

import pytest
import streamlit as st
from openpyxl import Workbook, load_workbook
from sqlalchemy import select, text
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import make_engine, session_scope
from secretary.db.models import DocumentFile
from secretary.services import (
    directory,
    documents,
    sending,
    transfer,
    uploads,
    variables,
)
from secretary.services import message_types as mts
from secretary.services.times import uae_time

PAGES = Path(secretary.ui.__file__).parent / "pages"
SRC = Path(secretary.ui.__file__).parent.parent
TODAY = dt.date(2026, 12, 4)
PDF = b"%PDF-1.4\n%fake\n"
HTML_LETTER = (
    b"<html><body><p>{{ ref }}</p><div>{{ recipient }}</div>"
    b"<div>[{{ recipient.engineer }}]</div><div>{{ body }}</div></body></html>"
)


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


@pytest.fixture
def engine(data):
    from secretary.db import init_db

    engine = make_engine()
    init_db(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def world(session, monkeypatch):
    monkeypatch.setattr(documents, "html_pdf_available", lambda: True)
    monkeypatch.setattr(
        documents,
        "html_to_pdf",
        lambda html, pdf: (Path(pdf).write_bytes(b"%PDF"), Path(pdf))[1],
    )
    mts.store_letter_template("en", HTML_LETTER, "html")
    project = directory.create_project(session, "Tower", "R18")
    recipient = directory.create_recipient(session, "SEWA", "PO Box 1", "Sam Carter")
    mt = mts.create_message_type(session, "NOC", "en")
    mts.update_template_texts(
        session,
        mt.templates[0],
        "NOC {{ project.name }}",
        "Dear {{ recipient.engineer }}",
    )
    session.commit()
    draft = sending.Draft(
        project=project,
        message_type=mt,
        language="en",
        date=TODAY,
        recipient=recipient,
        send_email=False,
    )
    return type(
        "W", (), {"project": project, "mt": mt, "recipient": recipient, "draft": draft}
    )


def _page(name, tab=None, **state):
    at = AppTest.from_file(str(PAGES / name), default_timeout=60)
    if tab:
        at.session_state["directory_page_tab"] = tab
    for key, value in state.items():
        at.session_state[key] = value
    return at.run()


def _reload(kind):
    engine = make_engine()
    with session_scope(engine) as s:
        records = (
            directory.list_recipients(s, include_archived=True)
            if kind == "recipient"
            else directory.list_projects(s, include_archived=True)
        )
        for record in records:
            s.expunge(record)
    engine.dispose()
    return records


def _workbook(sheets: dict) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _everything_on_screen(at) -> str:
    """All text the user can see: labels, values, captions, markdown, buttons."""
    parts = []
    for kind in ("text_input", "text_area", "button", "markdown", "caption", "error"):
        for el in getattr(at, kind):
            parts += [str(getattr(el, "label", "")), str(getattr(el, "value", ""))]
    return "\n".join(parts)


# ---- R1 ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("utc", "uae"),
    [
        (dt.datetime(2026, 3, 1, 19, 59), dt.datetime(2026, 3, 1, 23, 59)),
        (dt.datetime(2026, 3, 1, 20, 0), dt.datetime(2026, 3, 2, 0, 0)),
        (dt.datetime(2026, 12, 31, 23, 59), dt.datetime(2027, 1, 1, 3, 59)),
        (dt.datetime(2026, 7, 15, 12, 0), dt.datetime(2026, 7, 15, 16, 0)),  # summer
        (dt.datetime(2026, 1, 15, 12, 0), dt.datetime(2026, 1, 15, 16, 0)),  # winter
    ],
)
def test_r1_conversion_is_plus_four_all_year_and_crosses_midnight(utc, uae):
    """Time is UTC+4 with no daylight saving."""
    assert uae_time(utc) == uae


def test_r1_the_send_log_shows_each_letter_in_uae_time(session, world):
    """Given a letter created at 21:00 UTC, 'When' shows 01:00 the next day."""
    first = sending.send(session, world.draft)
    second = sending.send(session, world.draft, allow_duplicate=True)
    for doc, when in ((first, "2026-02-28 21:00:00"), (second, "2026-03-01 08:30:00")):
        session.execute(
            text("UPDATE document SET created_at = :w WHERE id = :i"),
            {"w": when, "i": doc.id},
        )
    session.commit()
    table = _page("send_log.py").dataframe[0].value
    assert sorted(table["When"]) == ["2026-03-01 01:00", "2026-03-01 12:30"]


def test_r1_viewing_pages_leaves_stored_times_unchanged(session, world):
    """Given existing rows, nothing stored is changed; only the display."""
    doc = sending.send(session, world.draft)
    uploads.add_upload(session, doc, "scan.pdf", PDF)
    session.execute(text("UPDATE document SET created_at = '2026-01-02 21:00:00'"))
    session.execute(
        text("UPDATE document_file SET uploaded_at = '2026-01-02 10:00:00'")
    )
    session.commit()
    for page in ("send_log.py", "timeline.py", "settings.py", "directory.py"):
        assert not _page(page).exception
    session.expire_all()
    stored = session.execute(text("SELECT created_at FROM document")).scalar()
    assert str(stored).startswith("2026-01-02 21:00")
    assert session.scalars(select(DocumentFile.uploaded_at)).one() == dt.datetime(
        2026, 1, 2, 10, 0
    )


def test_r1_two_uploads_each_read_in_uae_time_on_the_send_log(session, world):
    """Given a file uploaded at 10:00 UTC, the upload time reads 14:00."""
    doc = sending.send(session, world.draft)
    uploads.add_upload(session, doc, "a.pdf", PDF)
    uploads.add_upload(session, doc, "b.pdf", PDF)
    stamps = iter(["2026-01-02 10:00:00", "2026-01-02 21:15:00"])
    for file_id in session.scalars(select(DocumentFile.id)).all():
        session.execute(
            text("UPDATE document_file SET uploaded_at = :t WHERE id = :i"),
            {"t": next(stamps), "i": file_id},
        )
    session.commit()
    at = _page("send_log.py")
    shown = " ".join(t.value for t in at.get("text"))
    assert "02/01/2026 14:00" in shown
    assert "03/01/2026 01:15" in shown
    assert "02/01/2026 10:00" not in shown


def test_r1_no_page_formats_a_stored_clock_time_without_converting():
    """Every strftime with a clock part on a stored *_at value goes through uae_time."""
    offenders = []
    for path in (SRC / "ui").rglob("*.py"):
        for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            if (
                re.search(r"_at\b.*strftime|strftime.*_at\b", line)
                and "uae_time" not in line
            ):
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert not offenders, offenders


# ---- R2 ----------------------------------------------------------------------------


def test_r2_archived_records_have_no_link_picker_and_no_link_columns(session):
    """No link picker on the edit form of an archived project or recipient."""
    project = directory.create_project(session, "Old tower", "O1")
    recipient = directory.create_recipient(session, "Old authority")
    directory.set_links(recipient, projects=[project])
    directory.set_archived(session, project, True)
    directory.set_archived(session, recipient, True)
    session.commit()
    for tab, pick in (
        ("Projects", "edit_pick_project_0_True"),
        ("Recipients", "edit_pick_recipient_0_True"),
    ):
        at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=60)
        at.session_state["directory_page_tab"] = tab
        at.run()
        next(t for t in at.toggle if t.label == "Show archived").set_value(True).run()
        at.session_state[pick] = 1
        at.run()
        assert not at.exception
        assert not at.multiselect
        columns = set(at.dataframe[0].value.columns)
        assert not columns & {"Recipients", "Projects"}
        assert any(b.label == "Restore" for b in at.button)


def test_r2_a_recipient_is_added_without_any_project_and_stays_unlinked(session):
    """New recipient has no Projects picker and adding works without one."""
    session.commit()
    at = _page("directory.py", "Recipients")
    at.button(key="add_recipient").click().run()
    assert not at.multiselect
    next(t for t in at.text_input if t.label == "Recipient name").input("SEWA")
    next(b for b in at.button if b.label == "Add recipient").click().run()
    assert not at.exception and not at.error
    session.expire_all()
    (recipient,) = directory.list_recipients(session, include_archived=True)
    assert recipient.name == "SEWA" and recipient.projects == []


def test_r2_saving_a_project_edit_keeps_several_links(session):
    """Saving does not change existing links (several recipients at once)."""
    project = directory.create_project(session, "Tower", "R18")
    for name in ("A authority", "B authority", "C authority"):
        directory.set_links(
            directory.create_recipient(session, name), projects=[project]
        )
    session.commit()
    at = _page("directory.py", "Projects", edit_pick_project_0_False=1)
    next(t for t in at.text_input if t.label == "Project name").input("Tower 2")
    next(b for b in at.button if b.label == "Save project").click().run()
    assert not at.exception and not at.error
    session.expire_all()
    assert sorted(r.name for r in project.recipients) == [
        "A authority",
        "B authority",
        "C authority",
    ]


def test_r2_the_page_text_no_longer_offers_linking(session):
    """The page offers no choosing of links in the New dialogs."""
    session.commit()
    at = _page("directory.py", "Recipients")
    at.button(key="add_recipient").click().run()
    labels = [t.label for t in at.text_input] + [t.label for t in at.text_area]
    assert not any("Project" in label for label in labels)
    assert not at.selectbox or all("Project" not in s.label for s in at.selectbox)


# ---- R3 ----------------------------------------------------------------------------


def test_r3_arabic_engineer_name_is_added_in_the_dialog_and_shown_in_the_edit_form(
    session,
):
    """Entered in New recipient; the edit form shows it (Arabic text)."""
    session.commit()
    at = _page("directory.py", "Recipients")
    at.button(key="add_recipient").click().run()
    next(t for t in at.text_input if t.label == "Recipient name").input("هيئة الكهرباء")
    next(t for t in at.text_input if t.label == "Engineer name").input("م. سامي كارتر")
    next(b for b in at.button if b.label == "Add recipient").click().run()
    assert not at.exception and not at.error
    at = _page("directory.py", "Recipients", edit_pick_recipient_0_False=1)
    assert next(t for t in at.text_input if t.label == "Engineer name").value == (
        "م. سامي كارتر"
    )


def test_r3_an_archived_recipients_engineer_can_be_edited(session):
    """The edit form (also for archived recipients) shows and saves the engineer."""
    directory.set_archived(
        session, directory.create_recipient(session, "Old", "", "Sam"), True
    )
    session.commit()
    at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=60)
    at.session_state["directory_page_tab"] = "Recipients"
    at.run()
    next(t for t in at.toggle if t.label == "Show archived").set_value(True).run()
    at.session_state["edit_pick_recipient_0_True"] = 1
    at.run()
    box = next(t for t in at.text_input if t.label == "Engineer name")
    assert box.value == "Sam"
    box.input("Lee")
    next(b for b in at.button if b.label == "Save recipient").click().run()
    assert not at.exception and not at.error
    assert [r.engineer for r in _reload("recipient")] == ["Lee"]


def test_r3_a_refused_long_engineer_changes_nothing_in_the_new_dialog(session):
    """Over 200 characters: refused with a clear message and nothing is saved."""
    session.commit()
    at = _page("directory.py", "Recipients")
    at.button(key="add_recipient").click().run()
    next(t for t in at.text_input if t.label == "Recipient name").input("SEWA")
    next(t for t in at.text_input if t.label == "Engineer name").input("x" * 201)
    next(b for b in at.button if b.label == "Add recipient").click().run()
    assert any("200" in e.value for e in at.error)
    assert _reload("recipient") == []


def test_r3_each_recipient_prints_its_own_engineer(session, world):
    """The letter prints that recipient's engineer; another recipient's differs."""
    other = directory.create_recipient(session, "DEWA", "", "Lee Hart")
    none = directory.create_recipient(session, "MOEI")
    for recipient, expected in (
        (world.recipient, "Dear Sam Carter"),
        (other, "Dear Lee Hart"),
        (none, "Dear "),
    ):
        world.draft.recipient = recipient
        assert (
            sending.render(session, world.draft, "R").body.strip() == expected.strip()
        )


def test_r3_the_variable_reference_page_lists_the_variable(session):
    """recipient.engineer is listed with an example in the variable reference."""
    session.commit()
    at = _page("settings.py")
    assert not at.exception
    rows = [
        r for r in variables.reference_rows([]) if "recipient.engineer" in r["Variable"]
    ]
    assert len(rows) == 1 and rows[0]["Example"]
    shown = [
        str(v.value.to_string()) for v in at.dataframe if hasattr(v.value, "to_string")
    ]
    assert any("recipient.engineer" in s for s in shown)


def test_r3_excel_export_has_an_engineer_column_with_arabic(session):
    """The Recipients sheet has an Engineer column."""
    directory.create_recipient(session, "هيئة", "", "م. سامي")
    book = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    header = [c.value for c in book["Recipients"][1]]
    assert "Engineer" in header
    row = [c.value for c in book["Recipients"][2]]
    assert row[header.index("Engineer")] == "م. سامي"


def test_r3_import_creates_updates_and_never_erases_an_engineer(session):
    """Import with an empty or missing Engineer keeps the stored one."""
    directory.create_recipient(session, "SEWA", "PO Box 1", "Sam Carter")
    directory.create_recipient(session, "DEWA", "", "Lee Hart")
    report = transfer.import_workbook(
        session,
        _workbook(
            {
                "Recipients": [
                    ["Name", "Address", "Engineer"],
                    ["SEWA", "PO Box 9", None],  # empty cell
                    ["DEWA", "", "Kim Ray"],  # changed
                    ["NEW", "", "Ann Lee"],  # created
                ]
            }
        ),
    )
    assert report.ok, report.errors
    by_name = {
        r.name: r for r in directory.list_recipients(session, include_archived=True)
    }
    assert by_name["SEWA"].engineer == "Sam Carter"
    assert by_name["SEWA"].address == "PO Box 9"
    assert by_name["DEWA"].engineer == "Kim Ray"
    assert by_name["NEW"].engineer == "Ann Lee"
    old = transfer.import_workbook(
        session, _workbook({"Recipients": [["Name", "Address"], ["DEWA", "Z"]]})
    )
    assert old.ok
    assert by_name["DEWA"].engineer == "Kim Ray"


def test_r3_the_old_authorities_sheet_still_imports_with_an_engineer(session):
    """An old workbook's Authorities sheet keeps working (shares the import code)."""
    report = transfer.import_workbook(
        session,
        _workbook(
            {"Authorities": [["Name", "Address", "Engineer"], ["SEWA", "", "Sam"]]}
        ),
    )
    assert report.ok, report.errors
    assert [r.engineer for r in directory.list_recipients(session)] == ["Sam"]


# ---- R4 ----------------------------------------------------------------------------

ROLE_LABELS = [
    "Project manager name",
    "Project manager email",
    "Designer name",
    "Designer email",
    "Project surveyor name",
    "Project surveyor email",
]


def test_r4_the_new_project_dialog_and_edit_form_show_no_engineer_n_text(session):
    """The six role labels appear and no 'Engineer 1/2/3' text remains."""
    directory.create_project(session, "Tower", "R18")
    session.commit()
    at = _page("directory.py", "Projects")
    at.button(key="add_project").click().run()
    labels = [t.label for t in at.text_input]
    for label in ROLE_LABELS:
        assert label in labels
    assert not re.search(r"Engineer [123]", _everything_on_screen(at))
    at = _page("directory.py", "Projects", edit_pick_project_0_False=1)
    labels = [t.label for t in at.text_input]
    for label in ROLE_LABELS:
        assert label in labels
    assert not re.search(r"Engineer [123]", _everything_on_screen(at))


@pytest.mark.parametrize(
    ("box", "role"),
    [
        ("engineer1_email", "Project manager email"),
        ("engineer2_email", "Designer email"),
        ("engineer3_email", "Project surveyor email"),
    ],
)
def test_r4_a_bad_email_names_its_role_and_saves_nothing(session, box, role):
    """An invalid email names the role label in the error."""
    session.commit()
    at = _page("directory.py", "Projects")
    at.button(key="add_project").click().run()
    next(t for t in at.text_input if t.label == "Project name").input("Bridge")
    next(t for t in at.text_input if t.label == role).input("nope@")
    next(b for b in at.button if b.label == "Add project").click().run()
    assert any(role in e.value for e in at.error), [e.value for e in at.error]
    assert not any("Engineer" in e.value for e in at.error)
    assert _reload("project") == []


def test_r4_export_has_exactly_the_role_headers_and_no_engineer_n(session):
    """Excel export project columns use the new labels."""
    directory.create_project(
        session,
        "Tower",
        "R18",
        details={
            "engineer1_name": "Mo",
            "engineer2_name": "Dee",
            "engineer3_name": "Sue",
        },
    )
    book = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    header = [c.value for c in book["Projects"][1]]
    for label in ROLE_LABELS:
        assert label in header
    assert not [h for h in header if h and re.match(r"Engineer \d", h)]
    row = dict(zip(header, [c.value for c in book["Projects"][2]], strict=False))
    assert (
        row["Project manager name"],
        row["Designer name"],
        row["Project surveyor name"],
    ) == (
        "Mo",
        "Dee",
        "Sue",
    )


def test_r4_an_old_workbook_fills_the_same_people_including_emails(session):
    """An old workbook with 'Engineer 1 name' etc. still imports into the same people."""
    old_header = ["Name"] + [
        f"Engineer {n} {p}" for n in (1, 2, 3) for p in ("name", "email")
    ]
    data = _workbook(
        {
            "Projects": [
                old_header,
                ["Tower", "A", "a@x.ae", "B", "b@x.ae", "C", "c@x.ae"],
            ]
        }
    )
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    (p,) = directory.list_projects(session)
    assert (p.engineer1_name, p.engineer1_email) == ("A", "a@x.ae")
    assert (p.engineer2_name, p.engineer2_email) == ("B", "b@x.ae")
    assert (p.engineer3_name, p.engineer3_email) == ("C", "c@x.ae")


def test_r4_template_variables_print_as_before(session, world):
    """{{ project.engineer1_name }} etc. are unchanged."""
    directory.update_project(
        session,
        world.project,
        "Tower",
        "R18",
        "",
        "active",
        {},
        {"engineer1_name": "Mo", "engineer2_email": "d@x.ae", "engineer3_name": "Sue"},
    )
    mts.update_template_texts(
        session,
        world.mt.templates[0],
        "S",
        "{{ project.engineer1_name }}|{{ project.engineer2_email }}|{{ project.engineer3_name }}",
    )
    assert sending.render(session, world.draft, "R").body == "Mo|d@x.ae|Sue"
    names = {v.name for v in variables.VARIABLES}
    assert {"project.engineer1_name", "project.engineer3_email"} <= names
    descriptions = " ".join(v.description for v in variables.VARIABLES)
    assert "Designer" in descriptions and "Project surveyor" in descriptions
    assert "Engineer 1" not in descriptions
