"""Each page renders without errors against a fresh data folder."""

import datetime as dt
from pathlib import Path

import pytest
import streamlit as st
from conftest import install_letters
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import Document
from secretary.services import directory
from secretary.services import message_types as mts

PAGES = Path(secretary.ui.__file__).parent / "pages"
NAMES = [
    "send",
    "timeline",
    "send_log",
    "invoices",
    "directory",
    "project_fields",
    "message_types",
    "settings",
]


@pytest.fixture(autouse=True)
def fresh_data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


@pytest.mark.parametrize("name", NAMES)
def test_page_renders(name):
    at = AppTest.from_file(str(PAGES / f"{name}.py"), default_timeout=30).run()
    assert not at.exception


def test_message_types_empty_state():
    at = AppTest.from_file(str(PAGES / "message_types.py"), default_timeout=30).run()
    assert not at.exception
    assert any("No message types yet" in i.value for i in at.info)
    assert any(b.label == "New message type" for b in at.button)


def test_message_type_created_in_service_shows_as_not_ready():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        mts.create_message_type(s, "NOC", "en", "ar")
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "message_types.py"), default_timeout=30).run()
    assert not at.exception
    assert any("Not ready to send" in w.value for w in at.warning)
    assert len([t for t in at.text_area if t.key.startswith("body_")]) == 2


def test_message_type_page_saves_texts_and_becomes_ready():
    install_letters("en")
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        mt = mts.create_message_type(s, "NOC", "en")
        template_id = mt.templates[0].id
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "message_types.py"), default_timeout=30).run()
    at.text_input(key=f"subj_{template_id}").input("NOC {{ project.name }}")
    at.text_area(key=f"body_{template_id}").input("Dear {{ recipient.name }}")
    next(b for b in at.button if b.label == "Save").click().run()
    assert not at.exception and not at.error
    at = at.run()
    assert any("Ready to send" in s.value for s in at.success)


def test_message_type_page_flags_invoice_only_placeholder():
    install_letters("en")
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        mt = mts.create_message_type(s, "NOC", "en")
        mts.update_template_texts(s, mt.templates[0], "NOC", "Pay {{ amount }}")
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "message_types.py"), default_timeout=30).run()
    assert not at.exception
    assert any("unknown placeholders: amount" in w.value for w in at.warning)


def test_settings_page_shows_letter_template_status():
    at = AppTest.from_file(str(PAGES / "settings.py"), default_timeout=30).run()
    assert not at.exception
    assert any("Not uploaded" in i.value for i in at.info)
    install_letters("en")
    at = AppTest.from_file(str(PAGES / "settings.py"), default_timeout=30).run()
    assert not at.exception
    assert any("Uploaded" in s.value for s in at.success)


def _seed_directory():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        project = directory.create_project(
            s, "Tower", "R18", details={"client_name": "Acme Co"}
        )
        recipient = directory.create_recipient(s, "SEWA", "PO Box 1\nSharjah")
        directory.set_links(recipient, projects=[project])
    engine.dispose()


def _select_row(at, key):
    """Pretend the user clicked the first row of a table."""
    at.session_state[key] = {"selection": {"rows": [0], "columns": [], "cells": []}}


def test_directory_page_lists_projects_and_recipients_with_their_links():
    _seed_directory()
    tables = {}
    for tab in ("Projects", "Recipients"):  # only the open tab is built
        at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=30)
        at.session_state["directory_page_tab"] = tab
        at.run()
        assert not at.exception
        tables[tab] = at.dataframe[0].value
    projects = tables["Projects"]
    assert projects.iloc[0]["Code"] == "R18" and projects.iloc[0]["Client"] == "Acme Co"
    assert projects.iloc[0]["Recipients"] == "SEWA"
    assert "Clients" not in projects.columns
    recipient = tables["Recipients"].iloc[0]
    assert (recipient["Name"], recipient["Address"]) == ("SEWA", "PO Box 1\nSharjah")
    assert recipient["Projects"] == "Tower"
    assert list(tables["Recipients"].columns) == [
        "Name",
        "Address",
        "Projects",
        "Archived",
    ]


def _edit_page(pick_key, record_id):
    at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=30)
    kind = pick_key.split("_")[2]  # edit_pick_<kind>_<gen>_<archived>
    tabs = {"project": "Projects", "recipient": "Recipients"}
    at.session_state["directory_page_tab"] = tabs[kind]
    at.session_state[pick_key] = record_id
    return at.run()


def test_recipient_details_and_links_can_be_changed():
    _seed_directory()
    at = _edit_page("edit_pick_recipient_0_False", 1)
    assert not at.exception
    next(t for t in at.text_input if t.label == "Recipient name").input("SEWA North")
    next(a for a in at.text_area if a.label.startswith("Address")).input("PO Box 9")
    next(m for m in at.multiselect if m.label == "Projects").unselect(1)
    next(b for b in at.button if b.label == "Save recipient").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        recipient = directory.list_recipients(s)[0]
        assert (recipient.name, recipient.address, recipient.projects) == (
            "SEWA North",
            "PO Box 9",
            [],
        )
    engine.dispose()


def test_a_recipient_name_that_exists_is_refused_with_a_message():
    _seed_directory()
    engine = make_engine()
    with session_scope(engine) as s:
        directory.create_recipient(s, "DEWA")
    engine.dispose()
    at = _edit_page("edit_pick_recipient_0_False", 2)  # DEWA is the second row
    next(t for t in at.text_input if t.label == "Recipient name").input("sewa")
    next(b for b in at.button if b.label == "Save recipient").click().run()
    assert not at.exception
    assert any("already exists" in e.value for e in at.error)


def test_the_recipient_form_asks_only_for_a_name_an_address_and_projects():
    _seed_directory()
    at = _edit_page("edit_pick_recipient_0_False", 1)
    labels = [t.label for t in at.text_input] + [a.label for a in at.text_area]
    assert labels == [
        "Recipient name",
        "Address lines (printed under the name in letters)",
    ]
    assert [m.label for m in at.multiselect] == ["Projects"]
    assert not any("ontact" in s.value for s in at.subheader)


def _send_a_letter_to(recipient_id):
    engine = make_engine()
    with session_scope(engine) as s:
        mt = mts.create_message_type(s, "NOC", "en")
        project = directory.list_projects(s)[0]
        s.add(
            Document(
                ref="SRM/R18/001",
                message_type_id=mt.id,
                project_id=project.id,
                recipient_id=recipient_id,
                language="en",
                doc_date=dt.date(2026, 1, 1),
            )
        )
    engine.dispose()


def test_a_recipient_that_was_used_is_kept_and_an_unused_one_is_deleted():
    _seed_directory()
    engine = make_engine()
    with session_scope(engine) as s:
        directory.create_recipient(s, "DEWA")
    engine.dispose()
    _send_a_letter_to(1)
    at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=30)
    at.session_state["directory_page_tab"] = "Recipients"
    _select_rows(at, "recipients_table_0_False", [0, 1])
    at.run()
    assert any(b.label == "Delete 2 selected recipients" for b in at.button)
    _delete_all_selected(at)
    assert not at.exception
    message = " ".join(e.value for e in at.error)
    assert "Deleted 1 recipient" in message and "Archive it instead" in message
    assert at.session_state["directory_page_tab"] == "Recipients"
    engine = make_engine()
    with session_scope(engine) as s:
        assert [r.name for r in directory.list_recipients(s)] == ["SEWA"]
    engine.dispose()


def test_project_code_and_client_text_can_be_changed():
    _seed_directory()
    at = _edit_page("edit_pick_project_0_False", 1)
    next(t for t in at.text_input if t.label == "Project code").input("R99")
    next(b for b in at.button if b.label == "Save project").click().run()
    assert not at.exception and not at.error
    at = _edit_page("edit_pick_project_0_False", 1)
    next(t for t in at.text_input if t.label == "Client").input("Beta Co")
    next(b for b in at.button if b.label == "Save project").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        project = directory.list_projects(s)[0]
        assert (project.code, project.client_name) == ("R99", "Beta Co")
    engine.dispose()


def test_after_saving_the_edit_form_closes_and_links_are_fresh():
    _seed_directory()
    at = _edit_page("edit_pick_recipient_0_False", 1)
    next(a for a in at.text_area if a.label.startswith("Address")).input("PO Box 9")
    next(b for b in at.button if b.label == "Save recipient").click().run()
    assert not at.exception and not at.error
    # no row stays selected, so nothing stale can be edited or saved by mistake
    assert not [b for b in at.button if b.label == "Save recipient"]
    assert at.session_state["_gen"] == 1


def test_the_project_form_picks_recipients_including_archived_ones():
    _seed_directory()
    engine = make_engine()
    with session_scope(engine) as s:
        old = directory.create_recipient(s, "Old Recipient")
        directory.set_archived(s, old, True)
    engine.dispose()
    at = _edit_page("edit_pick_project_0_False", 1)
    picker = next(m for m in at.multiselect if m.label == "Recipients")
    assert picker.options == ["Old Recipient (archived)", "SEWA"]
    assert picker.value == [1]


def _seed_projects(names=("Alpha", "Bravo", "Charlie")):
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        for i, name in enumerate(names):
            directory.create_project(s, name, f"R{i}")
    engine.dispose()


def _select_rows(at, key, rows):
    at.session_state[key] = {"selection": {"rows": rows, "columns": [], "cells": []}}


def _delete_all_selected(at, label="Delete "):
    next(b for b in at.button if b.label.startswith(label)).click().run()
    assert any("cannot be undone" in w.value for w in at.warning)  # asks first
    return next(b for b in at.button if b.label == "Yes, delete").click().run()


def test_several_selected_projects_are_deleted_in_one_go_and_the_tab_stays():
    _seed_projects()
    at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=30)
    at.session_state["directory_page_tab"] = "Projects"
    _select_rows(at, "projects_table_0_False", [0, 2])
    at.run()
    assert not at.exception
    assert any(b.label == "Delete 2 selected projects" for b in at.button)
    _delete_all_selected(at)
    assert not at.exception and not at.error
    assert any("Deleted 2 projects" in s.value for s in at.success)
    # still on the Projects tab, showing what is left
    assert at.session_state["directory_page_tab"] == "Projects"
    assert list(at.dataframe[0].value["Name"]) == ["Bravo"]


def test_cancelling_a_bulk_delete_keeps_everything():
    _seed_projects()
    at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=30)
    at.session_state["directory_page_tab"] = "Projects"
    _select_rows(at, "projects_table_0_False", [0, 1])
    at.run()
    next(b for b in at.button if b.label.startswith("Delete ")).click().run()
    next(b for b in at.button if b.label == "Cancel").click().run()
    assert not at.exception
    assert not [b for b in at.button if b.label == "Yes, delete"]
    engine = make_engine()
    with session_scope(engine) as s:
        assert len(directory.list_projects(s)) == 3
    engine.dispose()


def test_a_project_with_letters_is_kept_while_the_others_are_deleted():
    _seed_projects(("Alpha", "Bravo"))
    engine = make_engine()
    with session_scope(engine) as s:
        mt = mts.create_message_type(s, "NOC", "en")
        alpha = directory.list_projects(s)[0]
        s.add(
            Document(
                ref="SRM/R0/001",
                message_type_id=mt.id,
                project_id=alpha.id,
                language="en",
                doc_date=dt.date(2026, 1, 1),
            )
        )
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=30)
    at.session_state["directory_page_tab"] = "Projects"
    _select_rows(at, "projects_table_0_False", [0, 1])
    at.run()
    _delete_all_selected(at)
    assert not at.exception
    message = " ".join(e.value for e in at.error)
    assert (
        "Deleted 1 project" in message and "Alpha" in message and "Archive" in message
    )
    engine = make_engine()
    with session_scope(engine) as s:
        assert [p.name for p in directory.list_projects(s)] == ["Alpha"]
    engine.dispose()


def test_several_recipients_can_be_deleted_at_once():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        for name in ("One", "Two", "Three"):
            directory.create_recipient(s, name)
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "directory.py"), default_timeout=30)
    at.session_state["directory_page_tab"] = "Recipients"
    _select_rows(at, "recipients_table_0_False", [0, 1])  # sorted by name
    at.run()
    assert not at.exception
    assert any(b.label.startswith("Delete 2 selected") for b in at.button)
    _delete_all_selected(at)
    assert not at.exception and not at.error
    assert at.session_state["directory_page_tab"] == "Recipients"
    engine = make_engine()
    with session_scope(engine) as s:
        assert [r.name for r in directory.list_recipients(s)] == ["Two"]
    engine.dispose()


def test_deleting_one_project_leaves_you_on_the_projects_tab():
    _seed_projects(("Alpha", "Bravo"))
    at = _edit_page("edit_pick_project_0_False", 1)
    next(b for b in at.button if b.label == "Delete project Alpha").click().run()
    next(b for b in at.button if b.label == "Yes, delete").click().run()
    assert not at.exception and not at.error
    assert at.session_state["directory_page_tab"] == "Projects"
    assert list(at.dataframe[0].value["Name"]) == ["Bravo"]
