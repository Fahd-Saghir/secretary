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
from secretary.db.models import Authority, Client, Contact, Document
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
        project = directory.create_project(s, client, "Tower", "R18")
        authority = directory.create_authority(s, "SEWA", "PO Box 1\nSharjah")
        directory.set_links(authority, clients=[client], projects=[project])
        directory.create_contact(s, authority, "Plan Drawer", "Sam Carter", "sam@x.com")
        directory.create_contact(s, authority, "Chief")
    engine.dispose()


def _select_row(at, key):
    """Pretend the user clicked the first row of a table."""
    at.session_state[key] = {"selection": {"rows": [0], "columns": [], "cells": []}}


def test_clients_page_lists_the_three_kinds_with_their_links():
    _seed_directory()
    tables = {}
    for tab in ("Clients", "Projects", "Authorities"):  # only the open tab is built
        at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
        at.session_state["clients_page_tab"] = tab
        at.run()
        assert not at.exception
        tables[tab] = at.dataframe[0].value
    assert tables["Clients"].iloc[0]["Projects"] == "Tower"
    assert tables["Clients"].iloc[0]["Authorities"] == "SEWA"
    projects = tables["Projects"]
    assert (
        projects.iloc[0]["Code"] == "R18" and projects.iloc[0]["Clients"] == "Acme Co"
    )
    assert projects.iloc[0]["Authorities"] == "SEWA"
    authority = tables["Authorities"].iloc[0]
    assert (authority["Name"], authority["Address"]) == ("SEWA", "PO Box 1\nSharjah")
    assert authority["Contacts"] == "Plan Drawer – Sam Carter; Chief"
    assert (authority["Clients"], authority["Projects"]) == ("Acme Co", "Tower")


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
    tabs = {"client": "Clients", "project": "Projects", "authority": "Authorities"}
    at.session_state["clients_page_tab"] = tabs[kind]
    at.session_state[pick_key] = record_id
    return at.run()


def test_authority_details_and_links_can_be_changed():
    _seed_directory()
    at = _edit_page("edit_pick_authority_0_False", 1)
    assert not at.exception
    next(t for t in at.text_input if t.label == "Authority name").input("SEWA North")
    next(a for a in at.text_area if a.label.startswith("Address")).input("PO Box 9")
    next(m for m in at.multiselect if m.label == "Clients").unselect(1)
    next(b for b in at.button if b.label == "Save authority").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        authority = directory.list_authorities(s)[0]
        assert (authority.name, authority.address, authority.clients) == (
            "SEWA North",
            "PO Box 9",
            [],
        )
    engine.dispose()


def test_an_authority_name_that_exists_is_refused_with_a_message():
    _seed_directory()
    engine = make_engine()
    with session_scope(engine) as s:
        directory.create_authority(s, "DEWA")
    engine.dispose()
    at = _edit_page("edit_pick_authority_0_False", 2)  # DEWA is the second row
    next(t for t in at.text_input if t.label == "Authority name").input("sewa")
    next(b for b in at.button if b.label == "Save authority").click().run()
    assert not at.exception
    assert any("already exists" in e.value for e in at.error)


def _contacts_page(contact_rows=()):
    """The Authorities tab with SEWA open (and some of its contacts selected)."""
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = "Authorities"
    at.session_state["edit_pick_authority_0_False"] = 1
    if contact_rows:
        _select_rows(at, "authority_contacts_1_0_False", list(contact_rows))
    return at.run()


def test_selecting_an_authority_shows_its_contacts():
    _seed_directory()
    at = _contacts_page()
    assert not at.exception
    contacts = at.dataframe[1].value
    assert list(contacts["Title"]) == ["Plan Drawer", "Chief"]
    assert list(contacts["Email"]) == ["sam@x.com", ""]
    assert any(s.value == "Contacts of SEWA" for s in at.subheader)


def test_a_contact_with_only_a_title_can_be_added_and_a_missing_title_is_refused():
    _seed_directory()
    at = _contacts_page()
    next(b for b in at.button if b.label == "Add contact").click().run()
    assert any("Title is required" in e.value for e in at.error)
    next(t for t in at.text_input if t.label == "Title (e.g. Plan Drawer)").input(
        "Clerk"
    )
    next(b for b in at.button if b.label == "Add contact").click().run()
    assert not at.exception and not at.error
    assert any(s.value == "Contacts of SEWA" for s in at.subheader)
    engine = make_engine()
    with session_scope(engine) as s:
        authority = directory.list_authorities(s)[0]
        assert [c.title for c in authority.contacts] == [
            "Plan Drawer",
            "Chief",
            "Clerk",
        ]
    engine.dispose()


def test_a_contact_can_be_edited_and_an_invalid_email_is_refused():
    _seed_directory()
    at = _contacts_page([0])
    email = next(t for t in at.text_input if t.label == "Email (optional)")
    assert email.value == "sam@x.com"
    next(t for t in at.text_input if t.label == "Email (optional)").input("bad")
    next(b for b in at.button if b.label == "Save contact").click().run()
    assert any("not a valid email" in e.value for e in at.error)
    at = _contacts_page([0])
    next(t for t in at.text_input if t.label == "Email (optional)").input("NEW@x.com")
    next(t for t in at.text_input if t.label == "Title (e.g. Plan Drawer)").input(
        "Boss"
    )
    next(b for b in at.button if b.label == "Save contact").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        contact = s.scalars(select(Contact)).first()
        assert (contact.title, contact.email) == ("Boss", "new@x.com")
    engine.dispose()


def _send_a_letter_to(authority_id, contact_id):
    engine = make_engine()
    with session_scope(engine) as s:
        mt = mts.create_message_type(s, "NOC", "en")
        project = directory.list_projects(s)[0]
        s.add(
            Document(
                ref="SRM/R18/001",
                message_type_id=mt.id,
                project_id=project.id,
                authority_id=authority_id,
                contacts=[s.get(Contact, contact_id)],
                language="en",
                doc_date=dt.date(2026, 1, 1),
            )
        )
    engine.dispose()


def test_a_contact_that_was_used_is_kept_and_an_unused_one_is_deleted():
    _seed_directory()
    _send_a_letter_to(1, 1)
    at = _contacts_page([0, 1])  # Sam (used) and Chief (unused)
    _delete_all_selected(at, "Delete 2 selected contacts")
    assert not at.exception
    message = " ".join(e.value for e in at.error)
    assert "Deleted 1 contact" in message and "Archive it instead" in message
    assert "Plan Drawer – Sam Carter" in message
    assert at.session_state["clients_page_tab"] == "Authorities"
    engine = make_engine()
    with session_scope(engine) as s:
        assert [c.title for c in s.scalars(select(Contact))] == ["Plan Drawer"]
    engine.dispose()


def test_an_authority_that_was_used_is_kept_and_an_unused_one_is_deleted():
    _seed_directory()
    engine = make_engine()
    with session_scope(engine) as s:
        directory.create_authority(s, "DEWA")
    engine.dispose()
    _send_a_letter_to(1, 1)
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = "Authorities"
    _select_rows(at, "authorities_table_0_False", [0, 1])
    at.run()
    assert any(b.label == "Delete 2 selected authorities" for b in at.button)
    _delete_all_selected(at)
    assert not at.exception
    message = " ".join(e.value for e in at.error)
    assert "Deleted 1 authority" in message and "Archive it instead" in message
    assert at.session_state["clients_page_tab"] == "Authorities"
    engine = make_engine()
    with session_scope(engine) as s:
        assert [a.name for a in s.scalars(select(Authority))] == ["SEWA"]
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
    at = _edit_page("edit_pick_authority_0_False", 1)
    next(a for a in at.text_area if a.label.startswith("Address")).input("PO Box 9")
    next(b for b in at.button if b.label == "Save authority").click().run()
    assert not at.exception and not at.error
    # no row stays selected, so nothing stale can be edited or saved by mistake
    assert not [b for b in at.button if b.label == "Save authority"]
    assert at.session_state["_gen"] == 1


def test_client_and_project_forms_pick_authorities_including_archived_ones():
    _seed_directory()
    engine = make_engine()
    with session_scope(engine) as s:
        old = directory.create_authority(s, "Old Authority")
        directory.set_archived(s, old, True)
    engine.dispose()
    for key in ("edit_pick_client_0_False", "edit_pick_project_0_False"):
        at = _edit_page(key, 1)
        picker = next(m for m in at.multiselect if m.label == "Authorities")
        assert picker.options == ["Old Authority (archived)", "SEWA"]
        assert picker.value == [1]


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


def _delete_all_selected(at, label="Delete "):
    next(b for b in at.button if b.label.startswith(label)).click().run()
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


def test_several_clients_and_several_authorities_can_be_deleted_at_once():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        for name in ("One", "Two", "Three"):
            directory.create_client(s, name)
            directory.create_authority(s, name)
    engine.dispose()
    for tab, key, kind in (
        ("Clients", "clients_table_0_False", "client"),
        ("Authorities", "authorities_table_0_False", "authority"),
    ):
        at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
        at.session_state["clients_page_tab"] = tab
        _select_rows(at, key, [0, 1])  # both lists are sorted by name
        at.run()
        assert not at.exception
        assert any(b.label.startswith("Delete 2 selected") for b in at.button)
        _delete_all_selected(at)
        assert not at.exception and not at.error
        assert at.session_state["clients_page_tab"] == tab
    engine = make_engine()
    with session_scope(engine) as s:
        assert [c.name for c in directory.list_clients(s)] == ["Two"]
        assert [a.name for a in directory.list_authorities(s)] == ["Two"]
    engine.dispose()


def test_deleting_one_project_leaves_you_on_the_projects_tab():
    _seed_projects(("Alpha", "Bravo"))
    at = _edit_page("edit_pick_project_0_False", 1)
    next(b for b in at.button if b.label == "Delete project Alpha").click().run()
    next(b for b in at.button if b.label == "Yes, delete").click().run()
    assert not at.exception and not at.error
    assert at.session_state["clients_page_tab"] == "Projects"
    assert list(at.dataframe[0].value["Name"]) == ["Bravo"]
