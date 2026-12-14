"""Each page renders without errors against a fresh data folder."""

import datetime as dt
from pathlib import Path

import pytest
import streamlit as st
from conftest import install_letters
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import Client, Document
from secretary.services import directory
from secretary.services import message_types as mts

PAGES = Path(secretary.ui.__file__).parent / "pages"
NAMES = [
    "send",
    "timeline",
    "send_log",
    "invoices",
    "clients",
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
    at.text_area(key=f"body_{template_id}").input("Dear {{ contact.name }}")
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
        client = directory.create_client(s, "Acme Co", "ACME", address="Dubai\nUAE")
        directory.create_contact(s, client, "Sam Carter", "sam@x.com")
        directory.create_project(s, client, "Tower", "R18")
    engine.dispose()


def _select_row(at, key):
    """Pretend the user clicked the first row of a table."""
    at.session_state[key] = {"selection": {"rows": [0], "columns": [], "cells": []}}


def test_clients_page_lists_the_three_kinds_with_their_links():
    _seed_directory()
    tables = {}
    for tab in ("Clients", "Projects", "Contacts"):  # only the open tab is built
        at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
        at.session_state["clients_page_tab"] = tab
        at.run()
        assert not at.exception
        tables[tab] = at.dataframe[0].value
    assert tables["Clients"].iloc[0]["Projects"] == "Tower"
    projects = tables["Projects"]
    assert (
        projects.iloc[0]["Code"] == "R18" and projects.iloc[0]["Clients"] == "Acme Co"
    )
    assert tables["Contacts"].iloc[0]["Email"] == "sam@x.com"
    assert tables["Contacts"].iloc[0]["Clients"] == "Acme Co"


def test_deleting_a_client_asks_first_and_keeps_its_projects():
    _seed_directory()
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    _select_row(at, "clients_table_0_False")
    at.run()
    assert not at.exception
    next(b for b in at.button if b.label.startswith("Delete client")).click().run()
    assert any("cannot be undone" in w.value for w in at.warning)
    next(b for b in at.button if b.label == "Yes, delete").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        assert s.scalars(select(Client)).all() == []
        assert len(directory.list_projects(s)) == 1
    engine.dispose()


def test_selected_projects_can_be_moved_to_another_client_in_one_go():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        a = directory.create_client(s, "Acme")
        directory.create_client(s, "Beta")
        directory.create_project(s, a, "Alpha", "R1")
        directory.create_project(s, a, "Bravo", "R2")
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = "Projects"
    at.session_state["projects_table_0_False"] = {
        "selection": {"rows": [0, 1], "columns": [], "cells": []}
    }
    at.run()
    assert not at.exception
    next(r for r in at.radio if r.label == "What to do").set_value("replace")
    next(m for m in at.multiselect if m.label == "Clients").select(2)  # Beta
    at.run()
    next(b for b in at.button if b.label == "Apply").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        assert [[c.name for c in p.clients] for p in directory.list_projects(s)] == [
            ["Beta"],
            ["Beta"],
        ]
    engine.dispose()


def _edit_page(pick_key, record_id):
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    kind = pick_key.split("_")[2]  # edit_pick_<kind>_<gen>_<archived>
    at.session_state["clients_page_tab"] = kind.capitalize() + "s"
    at.session_state[pick_key] = record_id
    return at.run()


def test_contact_details_and_links_can_be_changed():
    _seed_directory()
    at = _edit_page("edit_pick_contact_0_False", 1)
    assert not at.exception
    next(t for t in at.text_input if t.label == "Email").input("new@x.com")
    next(t for t in at.text_input if t.label == "Role").input("Director")
    next(m for m in at.multiselect if m.label == "Clients").unselect(
        1
    )  # no longer Acme's
    next(b for b in at.button if b.label == "Save contact").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        contact = directory.list_contacts(s)[0]
        assert (contact.email, contact.role, contact.clients) == (
            "new@x.com",
            "Director",
            [],
        )
    engine.dispose()


def test_project_code_and_client_details_can_be_changed():
    _seed_directory()
    at = _edit_page("edit_pick_project_0_False", 1)
    next(t for t in at.text_input if t.label == "Project code").input("R99")
    next(b for b in at.button if b.label == "Save project").click().run()
    assert not at.exception and not at.error
    at = _edit_page("edit_pick_client_0_False", 1)
    next(t for t in at.text_input if t.label == "Abbreviation").input("AC")
    next(b for b in at.button if b.label == "Save client").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        assert directory.list_projects(s)[0].code == "R99"
        assert directory.list_clients(s)[0].abbreviation == "AC"
    engine.dispose()


def test_after_saving_the_edit_form_closes_and_links_are_fresh():
    _seed_directory()
    at = _edit_page("edit_pick_contact_0_False", 1)
    next(t for t in at.text_input if t.label == "Role").input("Director")
    next(b for b in at.button if b.label == "Save contact").click().run()
    assert not at.exception and not at.error
    # no row stays selected, so nothing stale can be edited or saved by mistake
    assert not [b for b in at.button if b.label == "Save contact"]
    assert at.session_state["_gen"] == 1


def test_contact_pickers_show_the_email_to_tell_namesakes_apart():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        directory.create_contact(s, None, "Mohammed Ali", "m1@x.com")
        directory.create_contact(s, None, "Mohammed Ali", "m2@y.com")
        directory.create_client(s, "Acme")
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_table_0_False"] = {
        "selection": {"rows": [0], "columns": [], "cells": []}
    }
    at.run()
    picker = next(m for m in at.multiselect if m.label == "Contacts")
    assert sorted(picker.options) == [
        "Mohammed Ali <m1@x.com>",
        "Mohammed Ali <m2@y.com>",
    ]


def _seed_projects(names=("Alpha", "Bravo", "Charlie")):
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        client = directory.create_client(s, "Acme")
        for i, name in enumerate(names):
            directory.create_project(s, client, name, f"R{i}")
    engine.dispose()


def _select_rows(at, key, rows):
    at.session_state[key] = {"selection": {"rows": rows, "columns": [], "cells": []}}


def _delete_all_selected(at):
    next(b for b in at.button if b.label.startswith("Delete ")).click().run()
    assert any("cannot be undone" in w.value for w in at.warning)  # asks first
    return next(b for b in at.button if b.label == "Yes, delete").click().run()


def test_several_selected_projects_are_deleted_in_one_go_and_the_tab_stays():
    _seed_projects()
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = "Projects"
    _select_rows(at, "projects_table_0_False", [0, 2])
    at.run()
    assert not at.exception
    assert any(b.label == "Delete 2 selected projects" for b in at.button)
    _delete_all_selected(at)
    assert not at.exception and not at.error
    assert any("Deleted 2 projects" in s.value for s in at.success)
    # still on the Projects tab, showing what is left
    assert at.session_state["clients_page_tab"] == "Projects"
    assert list(at.dataframe[0].value["Name"]) == ["Bravo"]


def test_cancelling_a_bulk_delete_keeps_everything():
    _seed_projects()
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = "Projects"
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
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = "Projects"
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


def test_several_clients_and_several_contacts_can_be_deleted_at_once():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        for name in ("One", "Two", "Three"):
            directory.create_client(s, name)
            directory.create_contact(s, None, name, f"{name.lower()}@x.com")
    engine.dispose()
    for tab, key, kind in (
        ("Clients", "clients_table_0_False", "client"),
        ("Contacts", "contacts_table_0_False", "contact"),
    ):
        at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
        at.session_state["clients_page_tab"] = tab
        _select_rows(at, key, [0, 1])  # Contacts and clients are sorted by name
        at.run()
        assert not at.exception
        assert any(b.label == f"Delete 2 selected {kind}s" for b in at.button)
        _delete_all_selected(at)
        assert not at.exception and not at.error
        assert at.session_state["clients_page_tab"] == tab
    engine = make_engine()
    with session_scope(engine) as s:
        assert [c.name for c in directory.list_clients(s)] == ["Two"]
        assert [c.name for c in directory.list_contacts(s)] == ["Two"]
    engine.dispose()


def test_deleting_one_project_leaves_you_on_the_projects_tab():
    _seed_projects(("Alpha", "Bravo"))
    at = _edit_page("edit_pick_project_0_False", 1)
    next(b for b in at.button if b.label == "Delete project Alpha").click().run()
    next(b for b in at.button if b.label == "Yes, delete").click().run()
    assert not at.exception and not at.error
    assert at.session_state["clients_page_tab"] == "Projects"
    assert list(at.dataframe[0].value["Name"]) == ["Bravo"]
