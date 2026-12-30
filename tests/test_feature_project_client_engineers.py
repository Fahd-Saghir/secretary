"""A project's client text and three engineers: storage, letters, Excel, upgrade, page."""

import datetime as dt
import io
from pathlib import Path

import pytest
import streamlit as st
from alembic import command
from docx import Document
from openpyxl import Workbook, load_workbook
from sqlalchemy import text
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import CustomFieldDef, Project
from secretary.db.session import alembic_config
from secretary.services import (
    cover,
    custom_fields,
    directory,
    documents,
    transfer,
    variables,
)
from secretary.services import message_types as mts

PAGES = Path(secretary.ui.__file__).parent / "pages"
FIELDS = [
    "project.client",
    *(f"project.engineer{n}_{p}" for n in (1, 2, 3) for p in ("name", "email")),
]
DETAIL_HEADINGS = [
    "Client",
    "Engineer 1 name",
    "Engineer 1 email",
    "Engineer 2 name",
    "Engineer 2 email",
    "Engineer 3 name",
    "Engineer 3 email",
]
FULL = {
    "client_name": "Acme Ltd",
    "engineer1_name": "Sam Carter",
    "engineer1_email": "sam@acme.com",
    "engineer2_name": "Lee Hart",
    "engineer2_email": "lee@acme.com",
    "engineer3_name": "Ana Cruz",
    "engineer3_email": "ana@acme.com",
}


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


def stored(project) -> dict:
    return {column: getattr(project, column) for column in FULL}


# ---- R1: client text ------------------------------------------------------------


def test_r1_create_and_update_store_the_client(session):
    project = directory.create_project(
        session, None, "Tower", details={"client_name": "  Acme Ltd  "}
    )
    assert project.client_name == "Acme Ltd"
    directory.update_project(
        session, project, "Tower", "", "", "active", {}, {"client_name": "Beta Co"}
    )
    assert project.client_name == "Beta Co"


def test_r1_an_empty_client_saves_and_a_new_project_has_none(session):
    plain = directory.create_project(session, None, "Plain")
    assert stored(plain) == dict.fromkeys(FULL, "")
    blank = directory.create_project(
        session, None, "Blank", details={"client_name": " "}
    )
    assert blank.client_name == ""


def test_r1_client_length_limit_is_200(session):
    ok = directory.create_project(
        session, None, "Ok", details={"client_name": "x" * 200}
    )
    assert len(ok.client_name) == 200
    with pytest.raises(ValueError, match="Client must be at most 200 characters"):
        directory.create_project(
            session, None, "Long", details={"client_name": "x" * 201}
        )
    assert [p.name for p in directory.list_projects(session)] == ["Ok"]
    with pytest.raises(ValueError, match="Client must be at most 200"):
        directory.update_project(
            session, ok, "Renamed", "", "", "active", {}, {"client_name": "x" * 201}
        )
    assert (ok.name, len(ok.client_name)) == ("Ok", 200)  # nothing was changed


def test_r1_arabic_client_is_kept(session):
    project = directory.create_project(
        session, None, "برج", details={"client_name": "شركة الأمل"}
    )
    session.flush()
    session.expire(project)
    assert project.client_name == "شركة الأمل"


# ---- R2: engineers ----------------------------------------------------------------


def test_r2_email_only_name_only_and_empty_engineers_are_saved(session):
    project = directory.create_project(
        session,
        None,
        "Tower",
        details={
            "engineer1_email": "Sam@Acme.com",
            "engineer2_name": "Lee Hart",
            "engineer3_name": "",
        },
    )
    assert project.engineer1_email == "sam@acme.com"  # lower case, like contacts
    assert (project.engineer1_name, project.engineer2_email) == ("", "")
    assert project.engineer2_name == "Lee Hart"
    assert (project.engineer3_name, project.engineer3_email) == ("", "")


def test_r2_a_bad_email_names_the_engineer_and_changes_nothing(session):
    project = directory.create_project(session, None, "Tower", details=FULL)
    with pytest.raises(ValueError, match=r"Engineer 2 email: 'x@' is not a valid"):
        directory.update_project(
            session,
            project,
            "Renamed",
            "",
            "",
            "closed",
            {},
            {"client_name": "Other", "engineer2_email": "x@"},
        )
    assert (project.name, project.status, project.client_name) == (
        "Tower",
        "active",
        "Acme Ltd",
    )
    with pytest.raises(ValueError, match="Engineer 3 email"):
        directory.create_project(
            session, None, "New", details={"engineer3_email": "bad"}
        )
    assert [p.name for p in directory.list_projects(session)] == ["Tower"]


def test_r2_an_empty_value_clears_a_slot_and_a_missing_one_keeps_it(session):
    project = directory.create_project(session, None, "Tower", details=FULL)
    directory.update_project(session, project, "Tower", "", "", "active", {})
    assert stored(project) == FULL  # no details passed: nothing changes
    directory.update_project(
        session,
        project,
        "Tower",
        "",
        "",
        "active",
        {},
        {"engineer2_name": "", "engineer2_email": ""},
    )
    assert (project.engineer2_name, project.engineer2_email) == ("", "")
    assert project.engineer1_email == "sam@acme.com"
    assert project.client_name == "Acme Ltd"


def test_r2_an_unknown_column_is_a_bug(session):
    with pytest.raises(KeyError):
        directory.create_project(
            session, None, "Tower", details={"engineer4_name": "x"}
        )


def test_r2_two_slots_may_hold_the_same_person(session):
    project = directory.create_project(
        session,
        None,
        "Tower",
        details={"engineer1_email": "a@x.com", "engineer3_email": "a@x.com"},
    )
    assert project.engineer1_email == project.engineer3_email == "a@x.com"


# ---- R3: letters, messages, notes -------------------------------------------------


def _project(**details) -> Project:
    return Project(name="Tower", code="T1", notes="", custom_values={}, **details)


def _context(project, **extra):
    context = documents.build_context(
        None, project, [], dt.date(2026, 12, 4), "REF-1", "Subject", "Body", {}
    )
    return context | extra


ALL_FIELDS = " | ".join("{{ " + f + " }}" for f in FIELDS)
ALL_VALUES = " | ".join(FULL.values())


def test_r3_message_text_and_subject_render_all_seven_fields():
    ctx = _context(_project(**FULL))
    assert documents.render_text(ALL_FIELDS, ctx) == ALL_VALUES
    assert documents.render_subject("{{ project.client }}", ctx) == "Acme Ltd"


def test_r3_email_note_renders_all_seven_fields():
    cover.save_cover_note("en", ALL_FIELDS)  # the note is checked when saved
    assert cover.render_cover_note("en", _context(_project(**FULL))) == ALL_VALUES


def test_r3_html_letter_renders_and_escapes(tmp_path):
    letter = tmp_path / "letter.html"
    letter.write_text(f"<html><body><p>{ALL_FIELDS}</p></body></html>", "utf-8")
    ctx = _context(_project(**{**FULL, "client_name": "Smith & <Sons>"}))
    out = documents.render_html(letter, ctx, tmp_path / "out.html")
    html = out.read_text(encoding="utf-8")
    assert "Smith &amp; &lt;Sons&gt;" in html
    assert "ana@acme.com" in html and "None" not in html


def _word_letter(path: Path, body: str) -> Path:
    doc = Document()
    doc.add_paragraph(body)
    doc.save(str(path))
    return path


def test_r3_word_letter_renders_all_seven_fields(tmp_path):
    letter = _word_letter(tmp_path / "t.docx", ALL_FIELDS)
    out = documents.render_docx(letter, _context(_project(**FULL)), tmp_path / "o.docx")
    assert [p.text for p in Document(str(out)).paragraphs] == [ALL_VALUES]


def test_r3_arabic_names_render_in_a_word_letter(tmp_path):
    letter = _word_letter(
        tmp_path / "t.docx", "{{ project.client }} {{ project.engineer1_name }}"
    )
    project = _project(client_name="شركة الأمل", engineer1_name="سام")
    out = documents.render_docx(letter, _context(project), tmp_path / "o.docx")
    assert Document(str(out)).paragraphs[0].text == "شركة الأمل سام"


def test_r3_empty_and_never_saved_projects_print_empty_text_not_none(tmp_path):
    for project in (
        _project(),
        Project(name="Tower", code="", notes="", custom_values={}),
    ):
        ctx = _context(project)
        assert documents.render_text(ALL_FIELDS, ctx) == " | " * 6
    letter = _word_letter(tmp_path / "t.docx", "[" + ALL_FIELDS + "]")
    out = documents.render_docx(letter, ctx, tmp_path / "o.docx")
    assert "None" not in Document(str(out)).paragraphs[0].text


def test_r3_the_built_in_value_wins_over_a_stored_custom_value():
    project = _project(client_name="Built-in")
    project.custom_values = {"client": "Custom", "engineer1_name": "Custom"}
    ctx = _context(project)
    assert documents.render_text("{{ project.client }}", ctx) == "Built-in"
    assert documents.render_text("{{ project.engineer1_name }}", ctx) == ""


@pytest.mark.parametrize("field", FIELDS)
def test_r3_a_custom_field_cannot_use_a_new_key(session, field):
    key = field.removeprefix("project.")
    assert key in custom_fields.PROJECT_RESERVED_KEYS
    with pytest.raises(ValueError, match="filled in by the program"):
        custom_fields.create_definition(session, "project", key, "text", key=key)


def test_r3_the_reference_lists_each_field_once_even_with_an_old_custom_field(session):
    session.add(
        CustomFieldDef(scope="project", key="client", label="Client", field_type="text")
    )
    session.flush()
    fields = [
        (d.key, d.label, "x")
        for d in custom_fields.list_definitions(session, "project")
    ]
    rows = variables.reference_rows(fields)
    names = [r["Variable"] for r in rows]
    for field in FIELDS:
        assert names.count("{{ " + field + " }}") == 1
    row = next(r for r in rows if r["Variable"] == "{{ project.client }}")
    assert row["What it prints"].startswith("Client typed on the project")
    assert row["Letter template"] == row["Email note"] == "Yes"


def test_r3_message_type_accepts_the_new_names_and_test_letters_show_values(session):
    mt = mts.create_message_type(session, "NOC", "en")
    template = mt.templates[0]
    mts.update_template_texts(session, template, "{{ project.client }}", ALL_FIELDS)
    assert not [p for p in mts.check_template(mt, template) if "unknown" in p]
    context = mts._sample_context(session, "en", False)
    assert context["project"]["client"] == "Sample Client Co."
    assert context["project"]["engineer3_email"] == "engineer3@example.com"
    assert "None" not in documents.render_text(ALL_FIELDS, context)


# ---- R4: upgrade --------------------------------------------------------------------


def _insert(conn, sql: str) -> None:
    conn.execute(text(sql))


def _database_at_0010(engine) -> None:
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0010")
        for cid, name in ((1, "Beta Co"), (2, "Acme Ltd"), (3, "zeta"), (4, "شركة")):
            _insert(
                conn,
                "INSERT INTO client (id, name, abbreviation, notes, address, "
                f"archived, created_at) VALUES ({cid}, '{name}', '', '', '', 0, "
                "'2026-01-01')",
            )
        for pid, name in (
            (1, "Two clients"),
            (2, "One client"),
            (3, "None"),
            (4, "Ar"),
        ):
            _insert(
                conn,
                "INSERT INTO project (id, name, code, notes, status, custom_values, "
                f"archived, created_at) VALUES ({pid}, '{name}', 'R{pid}', '', "
                "'active', '{}', 0, '2026-01-01')",
            )
        for client_id, project_id in ((1, 1), (2, 1), (3, 2), (4, 4)):  # reverse order
            _insert(
                conn,
                f"INSERT INTO client_project VALUES ({client_id}, {project_id})",
            )
        _insert(
            conn,
            "INSERT INTO message_type (id, name, tracked_as_invoice, default_cc, "
            "ref_format, ref_scope, archived, created_at) "
            "VALUES (1, 'NOC', 0, '', '', 'continuous', 0, '2026-01-01')",
        )
        _insert(
            conn,
            "INSERT INTO document (id, ref, message_type_id, client_id, project_id, "
            "language, doc_date, params, subject, body, to_addresses, cc_addresses, "
            "bcc_address, official, status, error, docx_file, pdf_file, created_at) "
            "VALUES (1, 'SRM/R1/001', 1, 1, 1, 'en', '2026-01-01', '{}', '', '', "
            "'[]', '[]', '', 1, 'sent', '', '', '', '2026-01-01')",
        )


def _upgrade_to_0011(engine) -> None:
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0011")


def _client_names(engine) -> list[str]:
    with engine.connect() as conn:
        return [
            r[0]
            for r in conn.execute(text("SELECT client_name FROM project ORDER BY id"))
        ]


def test_r4_projects_get_the_first_linked_client_by_name(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    _database_at_0010(engine)
    _upgrade_to_0011(engine)
    assert _client_names(engine) == ["Acme Ltd", "zeta", "", "شركة"]
    with engine.connect() as conn:
        links = conn.execute(text("SELECT * FROM client_project ORDER BY 1")).all()
        assert [tuple(r) for r in links] == [(1, 1), (2, 1), (3, 2), (4, 4)]
        assert conn.execute(text("SELECT count(*) FROM client")).scalar() == 4
        doc = conn.execute(
            text("SELECT ref, client_id, project_id FROM document")
        ).one()
        assert tuple(doc) == ("SRM/R1/001", 1, 1)
        engineers = conn.execute(
            text("SELECT engineer1_name, engineer3_email FROM project")
        ).all()
        assert {tuple(r) for r in engineers} == {("", "")}
    engine.dispose()


def test_r4_start_up_makes_a_backup_before_upgrading(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    _database_at_0010(engine)
    init_db(engine)  # the real start-up path
    assert list(tmp_path.glob("old.db.before-*.bak"))
    engine.dispose()


def test_r4_a_second_start_never_overwrites_typed_or_cleared_values(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    _database_at_0010(engine)
    init_db(engine)
    with engine.begin() as conn:
        _insert(conn, "UPDATE project SET client_name = 'Typed' WHERE id = 1")
        _insert(conn, "UPDATE project SET client_name = '' WHERE id = 2")
    init_db(engine)
    assert _client_names(engine) == ["Typed", "", "", "شركة"]
    engine.dispose()


def test_r4_an_empty_database_upgrades(tmp_path):
    engine = make_engine(tmp_path / "empty.db")
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0010")
    init_db(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM project")).scalar() == 0
    engine.dispose()


def test_r4_upgraded_projects_work_through_the_models(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    _database_at_0010(engine)
    _upgrade_to_0011(engine)
    with session_scope(engine) as s:
        first = next(p for p in directory.list_projects(s) if p.name == "Two clients")
        assert first.client_name == "Acme Ltd"
        assert sorted(c.name for c in first.clients) == ["Acme Ltd", "Beta Co"]
        directory.update_project(
            s,
            first,
            first.name,
            first.code,
            "",
            "active",
            {},
            {"engineer1_name": "Sam"},
        )
    engine.dispose()


# ---- R5: Excel ------------------------------------------------------------------------


def _workbook(rows: list[list]) -> bytes:
    book = Workbook()
    book.active.title = "Projects"
    for row in rows:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _projects_sheet(session) -> list[tuple]:
    book = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    return list(book["Projects"].values)


def test_r5_export_has_the_seven_headings_after_clients(session):
    directory.create_project(session, None, "Tower", details=FULL)
    header, row = _projects_sheet(session)
    assert list(header[:5]) == ["Name", "Code", "Status", "Notes", "Clients"]
    assert list(header[5:12]) == DETAIL_HEADINGS
    assert list(row[5:12]) == list(FULL.values())


def test_r5_export_then_import_into_an_empty_database_gives_the_same_values(
    session, tmp_path
):
    directory.create_project(session, None, "Tower", details=FULL)
    directory.create_project(session, None, "برج", details={"client_name": "شركة"})
    data = transfer.export_workbook(session)
    engine = make_engine(tmp_path / "other.db")
    init_db(engine)
    with session_scope(engine) as other:
        report = transfer.import_workbook(other, data)
        assert report.ok, report.errors
        tower, arabic = sorted(directory.list_projects(other), key=lambda p: p.id)
        assert stored(tower) == FULL
        assert arabic.client_name == "شركة"
    engine.dispose()


def test_r5_import_updates_and_blank_cells_or_missing_columns_keep_values(session):
    directory.create_project(session, None, "Tower", details=FULL)
    header = ["Name", "Client", "Engineer 1 name", "Engineer 1 email"]
    report = transfer.import_workbook(
        session, _workbook([header, ["tower", "New Client", "", "NEW@acme.com"]])
    )
    assert report.ok and report.updated["Projects"] == 1
    (project,) = directory.list_projects(session)
    assert project.client_name == "New Client"
    assert project.engineer1_name == "Sam Carter"  # blank cell
    assert project.engineer1_email == "new@acme.com"
    assert project.engineer2_email == "lee@acme.com"  # column not in the file
    old = transfer.import_workbook(
        session, _workbook([["Name", "Code"], ["Tower", "Z"]])
    )
    assert old.ok and project.code == "Z"
    assert project.client_name == "New Client"  # an old workbook changes no details


def test_r5_new_projects_from_a_workbook_get_the_values(session):
    header = ["Name", "Client", "Engineer 2 name", "Engineer 2 email"]
    rows = [header, ["Bridge", "Acme", "Lee", "lee@acme.com"]]
    assert transfer.import_workbook(session, _workbook(rows)).ok
    (project,) = directory.list_projects(session)
    assert (project.client_name, project.engineer2_name) == ("Acme", "Lee")
    assert project.engineer2_email == "lee@acme.com"


def test_r5_a_bad_engineer_email_rejects_the_row_and_imports_nothing(session):
    rows = [
        ["Name", "Engineer 3 email"],
        ["Good", "ok@acme.com"],
        ["Bad", "not-an-email"],
    ]
    report = transfer.import_workbook(session, _workbook(rows))
    assert not report.ok
    assert len(report.errors) == 1
    assert report.errors[0].startswith("Projects row 3:")
    assert "Engineer 3 email" in report.errors[0]
    assert directory.list_projects(session) == []


def test_r5_a_custom_field_with_a_standard_heading_gets_a_different_column(session):
    session.add(
        CustomFieldDef(scope="project", key="client", label="Client", field_type="text")
    )
    session.flush()
    project = directory.create_project(
        session, None, "Tower", custom_values={"client": "Typed"}, details=FULL
    )
    header, row = _projects_sheet(session)
    assert header[5] == "Client" and row[5] == "Acme Ltd"
    assert header[-1] == "Client (field)" and row[-1] == "Typed"
    assert project.custom_values == {"client": "Typed"}


# ---- the Projects tab ------------------------------------------------------------------


def _page(pick=None):
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = "Projects"
    if pick:
        at.session_state["edit_pick_project_0_False"] = pick
    return at.run()


def _seed_page(*, custom_key="") -> None:
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        if custom_key:
            custom_fields.create_definition(
                s, "project", "Site", "text", key=custom_key
            )
        directory.create_project(
            s, None, "Tower", "R18", details={"client_name": "Old"}
        )
    engine.dispose()


def _box(at, label_prefix: str):
    return next(t for t in at.text_input if (t.key or "").startswith(label_prefix))


def _save(at):
    return next(b for b in at.button if b.label == "Save project").click().run()


def _reload() -> Project:
    engine = make_engine()
    with session_scope(engine) as s:
        project = directory.list_projects(s, include_archived=True)[0]
        s.expunge(project)
    engine.dispose()
    return project


def test_ui_edit_form_shows_client_and_three_engineer_rows():
    _seed_page()
    at = _page(pick=1)
    assert not at.exception
    labels = [t.label for t in at.text_input]
    for heading in DETAIL_HEADINGS:
        assert heading in labels
    assert _box(at, "detail_1_client_name").value == "Old"
    # after the main boxes and Notes
    assert labels.index("Client") > labels.index("Project code")


def test_ui_a_typed_client_and_engineers_are_saved_and_shown():
    _seed_page()
    at = _page(pick=1)
    _box(at, "detail_1_client_name").input("شركة الأمل")
    _box(at, "detail_1_engineer1_name").input("Sam")
    _box(at, "detail_1_engineer2_email").input("lee@acme.com")
    at = _save(at)
    assert not at.exception and not at.error
    project = _reload()
    assert project.client_name == "شركة الأمل"
    assert (project.engineer1_name, project.engineer2_email) == ("Sam", "lee@acme.com")
    at = _page(pick=1)
    table = at.dataframe[0].value
    assert table.iloc[0]["Client"] == "شركة الأمل"
    assert _box(at, "detail_1_engineer1_name").value == "Sam"


def test_ui_a_too_long_client_shows_an_error_and_stores_nothing():
    _seed_page()
    at = _page(pick=1)
    _box(at, "detail_1_client_name").input("x" * 201)
    at = _save(at)
    assert any("at most 200" in e.value for e in at.error)
    assert _reload().client_name == "Old"


def test_ui_a_bad_engineer_email_shows_the_error():
    _seed_page()
    at = _page(pick=1)
    _box(at, "detail_1_engineer3_email").input("nope")
    at = _save(at)
    assert any("Engineer 3 email" in e.value for e in at.error)
    assert _reload().engineer3_email == ""


def test_ui_clearing_a_filled_row_removes_it():
    _seed_page()
    engine = make_engine()
    with session_scope(engine) as s:
        project = directory.list_projects(s)[0]
        directory.update_project(
            s,
            project,
            "Tower",
            "R18",
            "",
            "active",
            {},
            {"engineer1_name": "Sam", "engineer1_email": "s@x.com"},
        )
    engine.dispose()
    at = _page(pick=1)
    _box(at, "detail_1_engineer1_name").input("")
    _box(at, "detail_1_engineer1_email").input("")
    _save(at)
    project = _reload()
    assert (project.engineer1_name, project.engineer1_email) == ("", "")


def test_ui_new_project_dialog_has_the_boxes_and_saves_them():
    _seed_page()
    at = _page()
    at.button(key="add_project").click().run()
    assert not at.exception
    new = [t for t in at.text_input if (t.key or "").startswith("detail_new_")]
    assert len(new) == 7
    next(t for t in at.text_input if t.label == "Project name").input("Bridge")
    _box(at, "detail_new_client_name").input("Acme")
    _box(at, "detail_new_engineer1_email").input("sam@acme.com")
    next(b for b in at.button if b.label == "Add project").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        bridge = next(p for p in directory.list_projects(s) if p.name == "Bridge")
        assert (bridge.client_name, bridge.engineer1_email) == ("Acme", "sam@acme.com")
    engine.dispose()


def test_ui_a_custom_field_labelled_client_does_not_hide_the_client_column():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        custom_fields.create_definition(s, "project", "Client", "text", key="cl")
        directory.create_project(
            s,
            None,
            "Tower",
            custom_values={"cl": "Typed"},
            details={"client_name": "Built-in"},
        )
    engine.dispose()
    row = _page().dataframe[0].value.iloc[0]
    assert row["Client"] == "Built-in"
    assert row["Client (field)"] == "Typed"


def test_ui_a_custom_field_keyed_client_name_does_not_break_the_page():
    _seed_page(custom_key="client_name")
    at = _page(pick=1)
    assert not at.exception
    at.button(key="add_project").click().run()
    assert not at.exception


def test_r3_settings_variable_reference_lists_the_new_fields():
    at = AppTest.from_file(str(PAGES / "settings.py"), default_timeout=30).run()
    assert not at.exception
    box = next(t for t in at.text_input if t.key == "settings_vars_search")
    box.input("engineer").run()
    table = at.dataframe[-1].value
    shown = set(table["Variable"])
    for field in FIELDS[1:]:
        assert "{{ " + field + " }}" in shown
    assert {"What it prints", "Letter template", "Email note"} <= set(table.columns)
