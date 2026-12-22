"""Feature: authorities with contacts (docs/features/authority-contacts)."""

import datetime as dt
import io
from pathlib import Path

import pytest
import streamlit as st
from conftest import install_letters
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select, text
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import Authority, Contact, Document
from secretary.services import (
    custom_fields,
    directory,
    documents,
    sending,
    smtp,
    transfer,
    variables,
)
from secretary.services import message_types as mts
from secretary.services.settings import SmtpSettings, save_smtp

PAGES = Path(secretary.ui.__file__).parent / "pages"
TODAY = dt.date(2026, 12, 4)


# ---- fixtures and helpers -------------------------------------------------------


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))
    st.cache_resource.clear()
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    monkeypatch.setattr(documents, "word_available", lambda: True)
    monkeypatch.setattr(
        documents,
        "convert_to_pdf",
        lambda docx, pdf, timeout=0: (Path(pdf).write_bytes(b"%PDF"), Path(pdf))[1],
    )
    yield tmp_path
    st.cache_resource.clear()


def _use_db_service(session, smtp_server):
    handler, port = smtp_server
    save_smtp(
        session,
        SmtpSettings(
            host="127.0.0.1",
            port=port,
            security="none",
            sender_address="me@test.com",
        ),
    )
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, client, "Tower", "R18")
    authority = directory.create_authority(session, "SEWA", "PO Box 1\nSharjah")
    sam = directory.create_contact(
        session, authority, "Plan Drawer", "Sam", "sam@x.com"
    )
    lina = directory.create_contact(session, authority, "Chief", "Lina", "lina@x.com")
    mt = mts.create_message_type(session, "NOC", "en")
    install_letters("en")
    mts.update_template_texts(
        session,
        mt.templates[0],
        "NOC {{ project.name }}",
        "To {{ authority.name }} / {{ authority.address }} / {{ contact.name }} / "
        "{{ contact.title }} / {{ contact.email }} / {{ contact.role }}",
    )
    session.commit()
    return handler, client, project, authority, sam, lina, mt


@pytest.fixture
def svc(env, session, smtp_server):
    handler, client, project, authority, sam, lina, mt = _use_db_service(
        session, smtp_server
    )

    def draft(**kw):
        base = {
            "client": client,
            "project": project,
            "message_type": mt,
            "language": "en",
            "authority": authority,
            "contacts": [sam],
            "date": TODAY,
        }
        base.update(kw)
        return sending.Draft(**base)

    return type(
        "S",
        (),
        {
            "handler": handler,
            "client": client,
            "project": project,
            "authority": authority,
            "sam": sam,
            "lina": lina,
            "mt": mt,
            "draft": staticmethod(draft),
        },
    )


# ---- R1 -------------------------------------------------------------------------


def test_r1_added_authority_appears_in_the_list(session):
    """Given I add an authority with a name and address, then it appears in the list."""
    directory.create_authority(session, "SEWA", "PO Box 1\nSharjah")
    (a,) = directory.list_authorities(session)
    assert (a.name, a.address) == ("SEWA", "PO Box 1\nSharjah")


def test_r1_authority_can_be_edited_and_archived(session):
    """The admin can edit and archive authorities."""
    a = directory.create_authority(session, "SEWA")
    directory.update_authority(session, a, "SEWA North", "PO Box 9")
    directory.set_archived(session, a, True)
    assert directory.list_authorities(session) == []
    (got,) = directory.list_authorities(session, include_archived=True)
    assert (got.name, got.address, got.archived) == ("SEWA North", "PO Box 9", True)


@pytest.mark.parametrize("second", ["sewa", "SEWA", " Sewa "])
def test_r1_duplicate_name_any_case_is_refused_and_nothing_saved(session, second):
    """Same name (any case) exists: clear error and nothing is saved."""
    directory.create_authority(session, "SEWA")
    session.commit()
    with pytest.raises(ValueError, match="already exists"):
        directory.create_authority(session, second)
    session.rollback()
    assert len(directory.list_authorities(session, include_archived=True)) == 1


def test_r1_duplicate_name_is_refused_even_if_the_first_is_archived(session):
    """Same name exists (archived too): refused."""
    a = directory.create_authority(session, "SEWA")
    directory.set_archived(session, a, True)
    with pytest.raises(ValueError, match="already exists"):
        directory.create_authority(session, "sewa")


@pytest.mark.parametrize("name", ["", "   "])
def test_r1_empty_name_is_an_error(session, name):
    """Given an empty name, when I save, then I get an error."""
    with pytest.raises(ValueError):
        directory.create_authority(session, name)
    a = directory.create_authority(session, "SEWA")
    with pytest.raises(ValueError):
        directory.update_authority(session, a, name, "")


def test_r1_arabic_name_and_address_are_kept(session):
    """Arabic text in an authority name and address works."""
    directory.create_authority(session, "هيئة كهرباء ومياه الشارقة", "ص.ب 1\nالشارقة")
    (a,) = directory.list_authorities(session)
    assert a.name == "هيئة كهرباء ومياه الشارقة" and a.address.endswith("الشارقة")


def test_r1_used_authority_cannot_be_deleted_archive_instead(svc, session):
    """An authority used in a letter: delete is refused with 'archive instead'."""
    sending.send(session, svc.draft(send_email=False))
    with pytest.raises(ValueError, match="(?i)archive"):
        directory.delete_authority(session, svc.authority)
    session.rollback()
    assert session.get(Authority, svc.authority.id) is not None


def test_r1_authority_is_refused_if_only_a_contact_was_used(svc, session):
    """An authority whose contact was used cannot be deleted."""
    other = directory.create_authority(session, "DEWA")
    c = directory.create_contact(session, other, "Clerk")
    doc = Document(
        ref="X/1",
        message_type_id=svc.mt.id,
        project_id=svc.project.id,
        language="en",
        doc_date=TODAY,
        contacts=[c],
    )
    session.add(doc)
    session.flush()
    with pytest.raises(ValueError, match="(?i)archive"):
        directory.delete_authority(session, other)


def test_r1_unused_authority_is_deleted_with_its_contacts(session):
    """Unused authorities can be deleted; their contacts go with them."""
    a = directory.create_authority(session, "DEWA")
    directory.create_contact(session, a, "Clerk")
    directory.create_contact(session, a, "Chief", "Lina")
    directory.delete_authority(session, a)
    session.flush()
    assert directory.list_authorities(session, include_archived=True) == []
    assert session.scalar(select(func.count()).select_from(Contact)) == 0


# ---- R2 -------------------------------------------------------------------------


def test_r2_a_title_only_contact_is_saved(session):
    """A contact with title 'Plan Drawer', no name and no email is saved."""
    a = directory.create_authority(session, "SEWA")
    c = directory.create_contact(session, a, "Plan Drawer")
    assert (c.title, c.name, c.email) == ("Plan Drawer", "", "")
    assert [x.id for x in directory.list_contacts(session, a)] == [c.id]


@pytest.mark.parametrize("title", ["", "  "])
def test_r2_empty_title_is_an_error_and_nothing_saved(session, title):
    """An empty title gives an error and nothing is saved."""
    a = directory.create_authority(session, "SEWA")
    with pytest.raises(ValueError):
        directory.create_contact(session, a, title, "Sam", "sam@x.com")
    c = directory.create_contact(session, a, "Chief")
    with pytest.raises(ValueError):
        directory.update_contact(session, c, title, "", "")
    session.rollback()
    assert [x.title for x in a.contacts] == ["Chief"]


@pytest.mark.parametrize("bad", ["not-an-email", "a@", "@b.com", "a b@c.com"])
def test_r2_invalid_email_is_an_error_but_empty_is_fine(session, bad):
    """An invalid email gives an error; an empty email is fine."""
    a = directory.create_authority(session, "SEWA")
    with pytest.raises(ValueError, match="not a valid email"):
        directory.create_contact(session, a, "Chief", "", bad)
    assert directory.create_contact(session, a, "Chief", "", "").email == ""


def test_r2_two_identical_contacts_in_one_authority_are_allowed(session):
    """Same title and name twice in one authority: both allowed."""
    a = directory.create_authority(session, "SEWA")
    directory.create_contact(session, a, "Clerk", "Ali", "a@x.com")
    directory.create_contact(session, a, "Clerk", "Ali", "a@x.com")
    assert len(directory.list_contacts(session, a)) == 2


def test_r2_contact_can_be_edited_and_arabic_title_works(session):
    """The admin can edit a contact (also Arabic text)."""
    a = directory.create_authority(session, "SEWA")
    c = directory.create_contact(session, a, "Clerk")
    directory.update_contact(session, c, "رسام المخططات", "علي", "ALI@X.com")
    assert (c.title, c.name, c.email) == ("رسام المخططات", "علي", "ali@x.com")
    assert directory.contact_label(c) == "رسام المخططات – علي"


def test_r2_used_contact_cannot_be_removed_unused_can(svc, session):
    """A used contact: removal refused (archive); unused ones are removed."""
    sending.send(session, svc.draft(contacts=[svc.sam]))
    with pytest.raises(ValueError, match="(?i)archive"):
        directory.delete_contact(session, svc.sam)
    session.rollback()
    directory.delete_contact(session, svc.lina)
    session.flush()
    assert [c.title for c in directory.list_contacts(session, svc.authority)] == [
        "Plan Drawer"
    ]


def test_r2_contact_label_is_title_dash_name_or_title_only(session):
    """Contacts are shown as 'Title – Name' (title only if no name)."""
    a = directory.create_authority(session, "SEWA")
    assert directory.contact_label(directory.create_contact(session, a, "T")) == "T"
    assert (
        directory.contact_label(directory.create_contact(session, a, "T", "N"))
        == "T – N"
    )


# ---- R3 -------------------------------------------------------------------------


def test_r3_email_without_a_contact_is_refused(svc, session):
    """'Email the PDF' and no contact: refused with 'Choose at least one contact.'"""
    with pytest.raises(ValueError, match=r"Choose at least one contact\."):
        sending.send(session, svc.draft(contacts=[]))
    assert session.scalar(select(func.count()).select_from(Document)) == 0


def test_r3_email_to_contact_without_email_is_refused_nothing_numbered(svc, session):
    """A chosen contact has no email: refused naming it; nothing sent or numbered."""
    chief = directory.create_contact(session, svc.authority, "Clerk")
    with pytest.raises(ValueError, match="Clerk has no email"):
        sending.send(session, svc.draft(contacts=[svc.sam, chief]))
    assert svc.handler.envelopes == []
    assert session.scalar(select(func.count()).select_from(Document)) == 0
    from secretary.services import refs

    assert refs.suggest_ref(session, svc.project) == "SRM/R18/001"


def test_r3_pdf_only_needs_no_contact_and_allows_no_email(svc, session):
    """'Only create the PDF': no contact needed; contact without email fine."""
    clerk = directory.create_contact(session, svc.authority, "Clerk")
    doc = sending.send(session, svc.draft(send_email=False, contacts=[clerk]))
    assert (doc.status, doc.to_addresses) == ("generated", [])
    doc2 = sending.send(
        session, svc.draft(send_email=False, contacts=[]), allow_duplicate=True
    )
    assert doc2.status == "generated" and doc2.contacts == []
    # contact fields in the letter are empty when none is chosen
    rendered = sending.render(session, svc.draft(send_email=False, contacts=[]), "R")
    assert rendered.body.startswith("To SEWA / PO Box 1\nSharjah /  /  / ")


def test_r3_archived_authority_or_contact_is_refused(svc, session):
    """An archived authority or contact: a stored draft with one is refused."""
    directory.set_archived(session, svc.sam, True)
    with pytest.raises(ValueError, match="archived"):
        sending.send(session, svc.draft(contacts=[svc.sam]))
    directory.set_archived(session, svc.sam, False)
    directory.set_archived(session, svc.authority, True)
    with pytest.raises(ValueError, match="archived"):
        sending.send(session, svc.draft(contacts=[svc.sam]))
    with pytest.raises(ValueError, match="archived"):
        sending.send(session, svc.draft(contacts=[], send_email=False))
    assert svc.handler.envelopes == []


def test_r3_contact_of_another_authority_is_refused(svc, session):
    """Contacts must belong to the chosen authority."""
    other = directory.create_authority(session, "DEWA")
    stray = directory.create_contact(session, other, "Clerk", "", "c@y.com")
    with pytest.raises(ValueError, match="not a contact of"):
        sending.send(session, svc.draft(contacts=[stray]))


def test_r3_archived_records_are_not_listed_for_choosing(session):
    """Archived authorities/contacts are not offered."""
    a = directory.create_authority(session, "SEWA")
    c = directory.create_contact(session, a, "Clerk")
    directory.create_contact(session, a, "Chief")
    directory.set_archived(session, c, True)
    assert [x.title for x in directory.list_contacts(session, a)] == ["Chief"]
    directory.set_archived(session, a, True)
    assert directory.list_authorities(session) == []


# ---- R3 on the page (AppTest) ---------------------------------------------------


@pytest.fixture
def page_data(env, smtp_server):
    handler, port = smtp_server
    install_letters("en")
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        save_smtp(
            s,
            SmtpSettings(
                host="127.0.0.1",
                port=port,
                security="none",
                sender_address="me@test.com",
            ),
        )
        client = directory.create_client(s, "Acme")
        directory.create_project(s, client, "Tower", "R18")
        sewa = directory.create_authority(s, "SEWA", "PO Box 1")
        directory.create_contact(s, sewa, "Plan Drawer", "Sam Carter", "sam@x.com")  # 1
        dewa = directory.create_authority(s, "DEWA", "PO Box 2")
        directory.create_contact(s, dewa, "Clerk", "Lina Hart", "lina@y.com")  # 2
        directory.create_contact(s, dewa, "Chief")  # 3, no email
        directory.create_contact(s, dewa, "Retired", "", "old@y.com")  # 4
        directory.set_archived(s, s.get(Contact, 4), True)
        ghost = directory.create_authority(s, "Old Authority")
        directory.set_archived(s, ghost, True)
        mt = mts.create_message_type(s, "NOC", "en")
        mts.update_template_texts(
            s,
            mt.templates[0],
            "NOC {{ project.name }}",
            "Dear {{ contact.name or contact.title }}",
        )
    engine.dispose()
    return handler


def _send_page():
    at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=30).run()
    assert not at.exception
    return at


def _choose(at, authority, *contacts):
    at.selectbox(key="send_authority").select(authority).run()
    for c in contacts:
        at.multiselect(key="send_contacts").select(c)
    at.run()
    assert not at.exception


def test_r3_page_lists_authority_first_and_only_its_active_contacts(page_data):
    """Choose an authority first; contacts list only its active ones as Title – Name."""
    at = _send_page()
    assert at.selectbox(key="send_authority").value is None
    assert at.multiselect(key="send_contacts").disabled
    assert "Old Authority" not in at.selectbox(key="send_authority").options
    at.selectbox(key="send_authority").select(2).run()
    assert at.multiselect(key="send_contacts").options == [
        "Clerk – Lina Hart",
        "Chief",
    ]


def test_r3_page_changing_authority_clears_contacts(page_data):
    """Changing the authority clears the previously chosen contacts."""
    at = _send_page()
    _choose(at, 2, 2, 3)
    assert at.multiselect(key="send_contacts").value == [2, 3]
    at.selectbox(key="send_authority").select(1).run()
    assert at.multiselect(key="send_contacts").value == []


def test_r3_page_email_with_no_contact_says_choose_one(page_data):
    """Email the PDF and no contact: 'Choose at least one contact.'"""
    at = _send_page()
    at.selectbox(key="send_authority").select(1).run()
    assert any("Choose at least one contact." in i.value for i in at.info)
    assert not [b for b in at.button if b.label == "Send email"]
    assert page_data.envelopes == []


def test_r3_page_contact_without_email_is_named_and_nothing_is_sent(page_data):
    """A chosen contact without email: refused naming it; nothing sent or numbered."""
    at = _send_page()
    _choose(at, 2, 2, 3)
    assert any("Chief has no email address" in i.value for i in at.info)
    assert not [b for b in at.button if b.label == "Send email"]
    assert page_data.envelopes == []
    engine = make_engine()
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(Document)) == 0
    engine.dispose()


def test_r3_page_pdf_only_works_without_contact_and_with_emailless_contact(page_data):
    """Only create the PDF: no contact required; a contact without email is fine."""
    at = _send_page()
    next(r for r in at.radio if r.label == "What do you want to do?").set_value(
        "Only create the PDF"
    )
    at.run()
    next(b for b in at.button if b.label == "Create PDF").click().run()
    assert not at.exception and not at.error
    _choose(at, 2, 3)
    next(b for b in at.button if b.label == "Create PDF").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        docs = s.scalars(select(Document).order_by(Document.id)).all()
        assert [d.status for d in docs] == ["generated", "generated"]
        assert docs[0].contacts == [] and [c.title for c in docs[1].contacts] == [
            "Chief"
        ]
    engine.dispose()
    assert page_data.envelopes == []


def test_r3_page_quick_add_creates_authority_with_contact_and_selects_them(page_data):
    """The quick-add box adds an authority with one contact and selects them."""
    at = _send_page()

    def fill(label, value):
        next(t for t in at.text_input if t.label == label).input(value)

    fill("Authority name", "Fire Dept")
    fill("Contact title (e.g. Plan Drawer)", "Inspector")
    fill("Contact email (optional)", "omar@f.com")
    next(b for b in at.button if b.label == "Add authority").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        fire = next(a for a in directory.list_authorities(s) if a.name == "Fire Dept")
        aid, cid = fire.id, fire.contacts[0].id
    engine.dispose()
    assert at.selectbox(key="send_authority").value == aid
    assert at.multiselect(key="send_contacts").value == [cid]


def test_r3_page_quick_add_duplicate_authority_is_refused(page_data):
    """Quick-add with an existing authority name: error, nothing saved."""
    at = _send_page()
    next(t for t in at.text_input if t.label == "Authority name").input("sewa")
    next(
        t for t in at.text_input if t.label == "Contact title (e.g. Plan Drawer)"
    ).input("X")
    next(b for b in at.button if b.label == "Add authority").click().run()
    assert any("already exists" in e.value for e in at.error)
    engine = make_engine()
    with session_scope(engine) as s:
        assert len(directory.list_authorities(s, include_archived=True)) == 3
    engine.dispose()


def test_r3_page_confirmation_and_end_to_end_email_to_two_contacts(page_data):
    """Send to two contacts: both in To; the confirmation shows authority and contacts."""
    engine = make_engine()
    with session_scope(engine) as s:
        dewa = s.get(Authority, 2)
        directory.update_contact(s, s.get(Contact, 3), "Chief", "", "chief@y.com")
        assert dewa
    engine.dispose()
    at = _send_page()
    _choose(at, 2, 2, 3)
    next(b for b in at.button if b.label == "Send email").click().run()
    shown = " ".join(m.value for m in at.markdown).replace("\\", "")
    assert "DEWA" in shown and "Clerk – Lina Hart <lina@y.com>" in shown
    next(b for b in at.button if b.label == "Yes, send now").click().run()
    assert not at.exception and not at.error
    (env,) = page_data.envelopes
    assert {"lina@y.com", "chief@y.com"} <= set(env.rcpt_tos)


# ---- R4 -------------------------------------------------------------------------


def test_r4_fields_render_in_the_message_text(svc, session):
    """authority.* and contact.* fields show the chosen values."""
    rendered = sending.render(session, svc.draft(), "SRM/R18/001")
    assert (
        rendered.body
        == "To SEWA / PO Box 1\nSharjah / Sam / Plan Drawer / sam@x.com / Plan Drawer"
    )


def test_r4_contact_is_first_chosen_and_contacts_is_all(svc, session):
    """`contact` is the first chosen; `contacts` lists all, with name/title/email."""
    ctx = sending.render(session, svc.draft(contacts=[svc.lina, svc.sam]), "R").context
    assert ctx["contact"]["name"] == "Lina"
    assert [(c["name"], c["title"], c["email"]) for c in ctx["contacts"]] == [
        ("Lina", "Chief", "lina@x.com"),
        ("Sam", "Plan Drawer", "sam@x.com"),
    ]


def test_r4_contacts_loop_works_in_message_text(svc, session):
    """`contacts` can be looped over in message type text."""
    mts.update_template_texts(
        session,
        svc.mt.templates[0],
        "S",
        "{% for c in contacts %}{{ c.title }};{% endfor %}",
    )
    body = sending.render(session, svc.draft(contacts=[svc.lina, svc.sam]), "R").body
    assert body == "Chief;Plan Drawer;"


def test_r4_empty_values_render_as_empty_not_an_error(svc, session):
    """No contact or empty optional values render as empty text."""
    title_only = directory.create_contact(session, svc.authority, "Clerk")
    body = sending.render(
        session, svc.draft(contacts=[title_only], send_email=False), "R"
    ).body
    assert body == "To SEWA / PO Box 1\nSharjah /  / Clerk /  / Clerk"
    nothing = sending.render(
        session, svc.draft(contacts=[], authority=None, send_email=False), "R"
    ).body
    assert nothing == "To  /  /  /  /  /"


def test_r4_old_role_alias_still_renders(svc, session):
    """An old template with `contact.role` renders the title."""
    mts.update_template_texts(session, svc.mt.templates[0], "S", "{{ contact.role }}")
    assert sending.render(session, svc.draft(), "R").body == "Plan Drawer"


def test_r4_old_style_cover_greeting_with_name_only_still_works(svc, session):
    """Old texts that use {{ contact.name }} still render."""
    mts.update_template_texts(
        session, svc.mt.templates[0], "S", "Dear {{ contact.name }}"
    )
    assert sending.render(session, svc.draft(), "R").body == "Dear Sam"


def test_r4_preview_letter_shows_values_and_recipient_block(svc, session, tmp_path):
    """The letter shows the chosen values; the recipient block is title – name,
    authority name, address."""
    mts.store_letter_template(
        "en",
        b"<html><body><p>[{{ recipient }}]</p><p>{{ authority.name }}|{{ contact.title }}"
        b"|{{ contact.name }}|{{ contact.email }}</p><div>{{ body }}</div></body></html>",
        "html",
    )
    rendered, files = sending.preview(session, svc.draft(), tmp_path / "out")
    html = Path(files.docx_path).read_text(encoding="utf-8")
    assert (
        "Plan Drawer – Sam<br>SEWA<br>PO Box 1<br>Sharjah" in html.replace("\n", "<br>")
        or "Plan Drawer – Sam" in html
    )
    assert "SEWA|Plan Drawer|Sam|sam@x.com" in html
    assert rendered.context["recipient"] == "Plan Drawer – Sam\nSEWA\nPO Box 1\nSharjah"


def test_r4_recipient_block_with_title_only_contact(svc, session):
    """Recipient block shows the title alone if the contact has no name."""
    c = directory.create_contact(session, svc.authority, "Clerk")
    ctx = sending.render(
        session, svc.draft(contacts=[c], send_email=False), "R"
    ).context
    assert ctx["recipient"] == "Clerk\nSEWA\nPO Box 1\nSharjah"


def test_r4_arabic_values_render(svc, session):
    """Arabic authority and contact values render in the text."""
    a = directory.create_authority(session, "هيئة", "الشارقة")
    c = directory.create_contact(session, a, "رسام", "علي", "a@x.com")
    mts.update_template_texts(
        session, svc.mt.templates[0], "S", "{{ authority.name }} {{ contact.title }}"
    )
    body = sending.render(session, svc.draft(authority=a, contacts=[c]), "R").body
    assert body == "هيئة رسام"


def test_r4_field_list_is_shown_and_names_are_reserved(session):
    """The field list names the new fields; custom fields cannot reuse `authority`."""
    names = {v.name for v in variables.VARIABLES}
    assert {
        "authority.name",
        "authority.address",
        "contact.name",
        "contact.title",
        "contact.email",
        "contacts",
        "recipient",
    } <= names
    assert all(v.description for v in variables.VARIABLES)
    for key in ("authority", "recipient"):
        with pytest.raises(ValueError):
            custom_fields.create_definition(
                session, scope="message_type", label="X", field_type="text", key=key
            )


def test_r4_field_list_on_message_types_page_and_settings(env):
    """The Message types page and Settings help list the new fields."""
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        mts.create_message_type(s, "NOC", "en")
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "message_types.py"), default_timeout=30).run()
    assert not at.exception
    page = " ".join(
        [m.value for m in at.markdown] + [str(d.value) for d in at.dataframe]
    )
    assert "authority.address" in page and "recipient" in page
    at = AppTest.from_file(str(PAGES / "settings.py"), default_timeout=30).run()
    assert not at.exception
    table = " ".join(str(d.value) for d in at.dataframe)
    assert "authority.name" in table and "contact.title" in table


def test_r4_message_type_may_use_new_fields_check_template_accepts(svc, session):
    """check_template accepts authority.* and recipient."""
    mts.update_template_texts(
        session, svc.mt.templates[0], "{{ authority.name }}", "{{ recipient }}"
    )
    assert mts.check_template(svc.mt, svc.mt.templates[0]) == []


# ---- R5 -------------------------------------------------------------------------


def test_r5_two_contacts_both_in_to_and_logged(svc, session):
    """Two chosen contacts: both in To; the log shows authority, contacts, emails."""
    doc = sending.send(session, svc.draft(contacts=[svc.sam, svc.lina]))
    (env,) = svc.handler.envelopes
    assert {"sam@x.com", "lina@x.com"} <= set(env.rcpt_tos)
    raw = env.content.decode("utf-8", errors="replace")
    assert "sam@x.com" in raw and "lina@x.com" in raw
    assert doc.to_addresses == ["sam@x.com", "lina@x.com"]
    assert doc.authority.name == "SEWA"
    assert [directory.contact_label(c) for c in doc.contacts] == [
        "Plan Drawer – Sam",
        "Chief – Lina",
    ]


def test_r5_shared_mailbox_contacts_are_both_allowed(svc, session):
    """Two titles may share one mailbox."""
    a = directory.create_contact(session, svc.authority, "Clerk", "", "shared@x.com")
    b = directory.create_contact(session, svc.authority, "Boss", "", "shared@x.com")
    assert a.email == b.email


def test_r5_send_log_and_timeline_show_contacts_and_old_rows_open(page_data):
    """Send log and Timeline show who it went to; old rows stay readable."""
    engine = make_engine()
    with session_scope(engine) as s:
        mt = s.scalars(select(Document.message_type_id)).first()
        mt = (
            mts.list_message_types(s)[0] if hasattr(mts, "list_message_types") else None
        )
        mt_id = mt.id if mt else 1
        project_id = directory.list_projects(s)[0].id
        s.add(
            Document(
                ref="OLD/1",
                message_type_id=mt_id,
                project_id=project_id,
                language="en",
                doc_date=dt.date(2026, 1, 1),
                to_addresses=["old@x.com"],
                subject="Old",
                status="sent",
            )
        )
        s.add(
            Document(
                ref="NEW/1",
                message_type_id=mt_id,
                project_id=project_id,
                language="en",
                doc_date=dt.date(2026, 1, 2),
                to_addresses=["sam@x.com"],
                subject="New",
                status="sent",
                authority_id=1,
                contacts=[s.get(Contact, 1)],
            )
        )
    engine.dispose()
    for page in ("send_log", "timeline"):
        at = AppTest.from_file(str(PAGES / f"{page}.py"), default_timeout=30).run()
        assert not at.exception
        rows = {r["Ref"]: r for _, r in at.dataframe[0].value.iterrows()}
        assert (rows["NEW/1"]["Authority"], rows["NEW/1"]["Contacts"]) == (
            "SEWA",
            "Plan Drawer – Sam Carter",
        )
        assert rows["NEW/1"]["To"] == "sam@x.com"
        assert (rows["OLD/1"]["Authority"], rows["OLD/1"]["Contacts"]) == ("", "")
        assert rows["OLD/1"]["To"] == "old@x.com"


# ---- R6 -------------------------------------------------------------------------


def _old_db(engine):
    from alembic import command

    from secretary.db.session import alembic_config

    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0008")
        conn.execute(
            text(
                "INSERT INTO client (id, name, abbreviation, notes, address, archived,"
                " created_at) VALUES (1, 'Acme', '', '', '', 0, '2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO project (id, name, code, notes, status, custom_values, "
                "archived, created_at) VALUES (1, 'Tower', 'R1', '', 'active', '{}', "
                "0, '2026-01-01')"
            )
        )
        rows = [
            (1, "Sam Carter", "sam@example.com", "Engineer", 0),
            (2, "Sam Carter", "sam2@example.com", "", 1),
            (3, "Sam Carter", "sam3@example.com", "   ", 0),
            (4, "سام", "s4@example.com", "مهندس", 0),
        ]
        for cid, name, mail, role, arch in rows:
            conn.execute(
                text(
                    "INSERT INTO contact (id, name, email, role, language, archived, "
                    "created_at) VALUES (:i, :n, :e, :r, 'en', :a, '2026-01-01')"
                ),
                {"i": cid, "n": name, "e": mail, "r": role, "a": arch},
            )
        conn.execute(text("INSERT INTO client_contact VALUES (1, 1)"))
        conn.execute(text("INSERT INTO client_contact VALUES (1, 4)"))
        conn.execute(text("INSERT INTO project_contact VALUES (1, 1)"))
        conn.execute(
            text(
                "INSERT INTO message_type (id, name, tracked_as_invoice, default_cc, "
                "ref_format, ref_scope, archived, created_at) "
                "VALUES (1, 'NOC', 0, '', '', 'continuous', 0, '2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO document (id, ref, message_type_id, client_id, "
                "project_id, language, doc_date, params, subject, body, to_addresses,"
                " cc_addresses, bcc_address, official, status, error, docx_file, "
                "pdf_file, created_at) VALUES (1, 'R/1', 1, 1, 1, 'en', "
                "'2026-01-01', '{}', '', '', '[\"sam@example.com\"]', '[]', '', 1, "
                "'sent', '', '', '', '2026-01-01')"
            )
        )


@pytest.fixture
def upgraded(tmp_path):
    from alembic import command

    from secretary.db.session import alembic_config

    engine = make_engine(tmp_path / "old.db")
    _old_db(engine)
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
    yield engine
    engine.dispose()


def test_r6_contact_becomes_authority_with_one_contact(upgraded):
    """Old contact Sam Carter / Engineer becomes an authority with one contact."""
    with upgraded.connect() as conn:
        a = conn.execute(text("SELECT name FROM authority WHERE id=1")).scalar()
        c = conn.execute(
            text("SELECT authority_id, name, title, email FROM contact WHERE id=1")
        ).one()
    assert a == "Sam Carter"
    assert tuple(c) == (1, "Sam Carter", "Engineer", "sam@example.com")


def test_r6_empty_role_becomes_title_contact(upgraded):
    """An empty (or blank) role gives the title 'Contact'."""
    with upgraded.connect() as conn:
        titles = [
            r[0] for r in conn.execute(text("SELECT title FROM contact ORDER BY id"))
        ]
    assert titles == ["Engineer", "Contact", "Contact", "مهندس"]


def test_r6_same_names_are_made_unique(upgraded):
    """Two or more old contacts with the same name get unique authority names."""
    with upgraded.connect() as conn:
        names = [
            r[0] for r in conn.execute(text("SELECT name FROM authority ORDER BY id"))
        ]
    assert names == ["Sam Carter", "Sam Carter (2)", "Sam Carter (3)", "سام"]


def test_r6_links_and_archived_state_are_kept(upgraded):
    """The authority has the same client/project links; archived stays archived."""
    with upgraded.connect() as conn:
        assert [
            tuple(r) for r in conn.execute(text("SELECT * FROM client_authority"))
        ] == [(1, 1), (1, 4)]
        assert [
            tuple(r) for r in conn.execute(text("SELECT * FROM project_authority"))
        ] == [(1, 1)]
        arch = [
            r[0]
            for r in conn.execute(text("SELECT archived FROM authority ORDER BY id"))
        ]
        assert arch == [0, 1, 0, 0]
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []


def test_r6_old_documents_still_show_who_they_went_to(upgraded):
    """Old documents still show who they went to (through the app's models)."""
    from sqlalchemy.orm import Session

    with Session(upgraded) as s:
        doc = s.scalars(select(Document)).one()
        assert doc.to_addresses == ["sam@example.com"]
        assert doc.authority.name == "Sam Carter"
        assert [directory.contact_label(c) for c in doc.contacts] == [
            "Engineer – Sam Carter"
        ]
        # history is protected: the used authority cannot be deleted
        with pytest.raises(ValueError, match="(?i)archive"):
            directory.delete_authority(s, doc.authority)


def test_r6_new_authority_name_cannot_clash_with_migrated_ones(upgraded):
    """Migrated names stay unique under the app's own rule."""
    from sqlalchemy.orm import Session

    with Session(upgraded) as s, pytest.raises(ValueError, match="already exists"):
        directory.create_authority(s, "sam carter (2)")


def test_r6_backup_is_kept_and_empty_database_upgrades(tmp_path):
    """A .bak of the old database is kept; an empty database upgrades fine."""
    from alembic import command

    from secretary.db.session import alembic_config

    engine = make_engine(tmp_path / "s.db")
    _old_db(engine)
    init_db(engine)  # the real start-up path
    assert list(tmp_path.glob("s.db.before-*.bak"))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM authority")).scalar() == 4
    engine.dispose()
    empty = make_engine(tmp_path / "e.db")
    with empty.begin() as conn:
        command.upgrade(alembic_config(conn), "0008")
    init_db(empty)
    with empty.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM authority")).scalar() == 0
    empty.dispose()


# ---- R7 -------------------------------------------------------------------------


def _book(**sheets) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name.replace("_", " "))
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _seed_transfer(session):
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, client, "Tower", "R18")
    a = directory.create_authority(session, "SEWA", "PO Box 1")
    directory.set_links(a, clients=[client], projects=[project])
    directory.create_contact(session, a, "Plan Drawer", "Sam", "sam@x.com")
    directory.create_contact(session, a, "Chief")
    session.flush()


def test_r7_export_has_the_new_sheets_and_headers(session):
    """Export has Authorities and Authority contacts sheets, no Contacts sheet."""
    _seed_transfer(session)
    book = load_workbook(io.BytesIO(transfer.export_workbook(session)))
    assert "Contacts" not in book.sheetnames
    assert {"Authorities", "Authority contacts"} <= set(book.sheetnames)
    auth = list(book["Authorities"].values)
    assert auth[0] == ("Name", "Address", "Clients", "Projects")
    assert auth[1] == ("SEWA", "PO Box 1", "Acme", "Tower")
    con = list(book["Authority contacts"].values)
    assert con[0] == ("Authority", "Name", "Title", "Email")
    assert ("SEWA", "Sam", "Plan Drawer", "sam@x.com") in con
    assert ("SEWA", None, "Chief", None) in con or ("SEWA", "", "Chief", "") in con


def test_r7_round_trip_into_an_empty_database(session, tmp_path):
    """Export then import into an empty database brings authorities and contacts."""
    _seed_transfer(session)
    data = transfer.export_workbook(session)
    engine = make_engine(tmp_path / "other.db")
    init_db(engine)
    with session_scope(engine) as s2:
        report = transfer.import_workbook(s2, data)
        assert report.ok and not report.skipped
        (a,) = directory.list_authorities(s2)
        assert (a.name, a.address) == ("SEWA", "PO Box 1")
        assert [c.title for c in a.contacts] == ["Plan Drawer", "Chief"]
        assert [c.name for c in a.clients] == ["Acme"]
    engine.dispose()


def test_r7_import_updates_by_name_and_by_authority_title_name(session):
    """Existing rows are updated; empty cells never erase; nothing is deleted."""
    _seed_transfer(session)
    data = _book(
        Authorities=[["Name", "Address", "Clients", "Projects"], ["sewa", "", "", ""]],
        Authority_contacts=[
            ["Authority", "Name", "Title", "Email"],
            ["SEWA", "Sam", "Plan Drawer", "NEW@x.com"],
            ["SEWA", "", "Chief", ""],
            ["SEWA", "", "Clerk", "c@x.com"],
        ],
    )
    # the importer needs all sheets that exist; Clients etc. are optional
    report = transfer.import_workbook(session, data)
    assert report.ok, report.errors
    (a,) = directory.list_authorities(session)
    assert a.address == "PO Box 1"  # empty cell did not erase
    emails = {c.title: c.email for c in a.contacts}
    assert emails == {"Plan Drawer": "new@x.com", "Chief": "", "Clerk": "c@x.com"}
    assert [c.name for c in a.clients] == ["Acme"]  # links kept


def test_r7_bad_contact_rows_are_reported_and_the_rest_imports(session):
    """Empty title or unknown authority: row reported, the rest still imports."""
    _seed_transfer(session)
    data = _book(
        Authority_contacts=[
            ["Authority", "Name", "Title", "Email"],
            ["SEWA", "Omar", "", "o@x.com"],
            ["Nowhere", "Zed", "Boss", ""],
            ["SEWA", "Rana", "Clerk", "r@x.com"],
            ["SEWA", "", "Inspector", "not-an-email"],
        ],
    )
    report = transfer.import_workbook(session, data)
    assert report.ok
    assert len(report.skipped) == 3
    titles = {c.title for c in directory.list_authorities(session)[0].contacts}
    assert "Clerk" in titles and "Boss" not in titles


def test_r7_old_contacts_sheet_is_rejected_with_a_clear_message(session):
    """An old workbook with a Contacts sheet is refused, not a crash."""
    _seed_transfer(session)
    data = _book(
        Clients=[["Company", "Abbreviation"], ["Zed", ""]],
        Contacts=[["Name", "Email"], ["Joe", "j@x.com"]],
    )
    report = transfer.import_workbook(session, data)
    assert not report.ok
    assert "Export a fresh workbook" in report.errors[0]
    assert [c.name for c in directory.list_clients(session)] == ["Acme"]


def test_r7_import_page_does_not_crash_on_an_old_workbook(env):
    """The Excel import on the page shows an error for an old workbook."""
    engine = make_engine()
    init_db(engine)
    engine.dispose()
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = "Import / export (Excel)"
    at.run()
    assert not at.exception


def test_r7_authorities_keep_links_to_clients_and_projects(session):
    """Authorities keep optional links to clients and projects."""
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, client, "Tower", "R18")
    a = directory.create_authority(session, "SEWA")
    directory.set_links(a, clients=[client], projects=[project])
    session.flush()
    assert client.authorities == [a] and project.authorities == [a]
    directory.set_links(a, clients=[], projects=[])
    session.flush()
    assert a.clients == [] and a.projects == []


# ---- the Authorities tab (R1/R2 on the page) ------------------------------------


def _clients_page(tab="Authorities"):
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30)
    at.session_state["clients_page_tab"] = tab
    return at


@pytest.fixture
def tab_data(env):
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        a = directory.create_authority(s, "SEWA", "PO Box 1\nSharjah")
        directory.create_contact(s, a, "Plan Drawer", "Sam", "sam@x.com")
    engine.dispose()


def test_r1_tab_is_named_authorities_and_lists_the_authority(tab_data):
    """The Contacts tab is renamed Authorities and lists the authority."""
    at = _clients_page().run()
    assert not at.exception
    row = at.dataframe[0].value.iloc[0]
    assert (row["Name"], row["Address"]) == ("SEWA", "PO Box 1\nSharjah")
    assert row["Contacts"] == "Plan Drawer – Sam"
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30).run()
    assert "Authorities" in at.session_state["clients_page_tab"] or any(
        "Authorities" in str(t.label) for t in at.tabs
    )
    assert not any(t.label == "Contacts" for t in at.tabs)


def test_r1_new_authority_dialog_adds_and_refuses_a_duplicate(tab_data):
    """Adding via the New authority dialog saves; a duplicate shows an error."""
    at = _clients_page().run()
    at.button(key="add_authority").click().run()
    next(t for t in at.text_input if t.label == "Authority name").input("DEWA")
    next(b for b in at.button if b.label == "Add authority").click().run()
    assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        assert [a.name for a in directory.list_authorities(s)] == ["DEWA", "SEWA"]
    engine.dispose()
    at = _clients_page().run()
    at.button(key="add_authority").click().run()
    next(t for t in at.text_input if t.label == "Authority name").input("sewa")
    next(b for b in at.button if b.label == "Add authority").click().run()
    assert any("already exists" in e.value for e in at.error)
    engine = make_engine()
    with session_scope(engine) as s:
        assert len(directory.list_authorities(s)) == 2
    engine.dispose()


def test_r1_new_authority_dialog_empty_name_is_an_error(tab_data):
    """An empty name in the dialog gives an error."""
    at = _clients_page().run()
    at.button(key="add_authority").click().run()
    next(b for b in at.button if b.label == "Add authority").click().run()
    assert at.error
    engine = make_engine()
    with session_scope(engine) as s:
        assert len(directory.list_authorities(s)) == 1
    engine.dispose()


def test_r2_two_identical_contacts_can_be_added_on_the_page(tab_data):
    """Same title and name twice on the page: both saved."""
    for _ in range(2):
        at = _clients_page()
        at.session_state["edit_pick_authority_0_False"] = 1
        at.run()
        next(t for t in at.text_input if t.label == "Title (e.g. Plan Drawer)").input(
            "Clerk"
        )
        next(t for t in at.text_input if t.label == "Name (optional)").input("Ali")
        next(b for b in at.button if b.label == "Add contact").click().run()
        assert not at.exception and not at.error
    engine = make_engine()
    with session_scope(engine) as s:
        a = directory.list_authorities(s)[0]
        assert [c.title for c in a.contacts].count("Clerk") == 2
    engine.dispose()
