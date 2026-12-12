import datetime as dt
import re
import tempfile
from pathlib import Path

import streamlit as st

from secretary.db.models import Document
from secretary.services import (
    archive,
    backup,
    custom_fields,
    directory,
    sending,
    smtp,
)
from secretary.services import message_types as mts
from secretary.ui.common import db, flash, render_custom_field, show_flash

st.title("Send")
show_flash()
st.session_state.setdefault("nonce", 0)  # changing it clears the typed fields
nonce = st.session_state["nonce"]


def _md(text: str) -> str:
    """Escape text so that Streamlit's markdown shows it as typed."""
    return re.sub(r"([\\`*_{}\[\]()#+!|<>~$&-])", r"\\\1", text)


def _summary(draft, ref: str, rendered) -> list[tuple[str, str]]:
    rows = [
        ("To", ", ".join(f"{c.name} <{c.email}>" for c in draft.contacts)),
        ("CC", ", ".join(draft.cc) or "(none)"),
        ("Project", draft.project.name),
        ("Subject", rendered.subject),
        ("Reference", ref),
        ("Date", draft.date.strftime("%d/%m/%Y")),
        ("Letter", "Official (with stamp)" if draft.official else "Unofficial"),
    ]
    if draft.message_type.tracked_as_invoice:
        rows.append(("Amount", str(draft.params.get("amount", ""))))
    return rows


def _split_addresses(text: str) -> list[str]:
    return [a.strip() for a in text.replace(";", ",").split(",") if a.strip()]


with db() as session:
    if message := backup.warning(session):
        st.caption(f"⚠️ {message}")

    # the PDF made by the last "Only create the PDF", ready to download
    if last := st.session_state.get("last_generated"):
        made = session.get(Document, last)
        path = archive.absolute(made.pdf_file) if made else None
        if path and path.exists():
            st.success(f"Last PDF: {made.ref} - {made.subject}")
            st.download_button(
                "Download the PDF",
                path.read_bytes(),
                path.name,
                "application/pdf",
                key="download_last",
            )

    # ---- who -----------------------------------------------------------------
    clients = directory.list_clients(session)
    client_names = {0: "(no client)", **{c.id: c.name for c in clients}}
    col0, col00 = st.columns([3, 2], vertical_alignment="bottom")
    client_id = col0.selectbox(
        "Client (optional)", list(client_names), format_func=client_names.get
    )
    client = next((c for c in clients if c.id == client_id), None)
    only_linked = False
    if client:
        only_linked = col00.checkbox(
            "Only linked projects and contacts",
            value=True,
            key="send_only_linked",
            help="Untick to choose from every project and contact.",
        )
    scope = client if only_linked else None

    # ---- add a contact or project without leaving this screen ---------------
    with st.expander("Add a contact or project"):
        contact_tab, project_tab = st.tabs(["New contact", "New project"])
        with contact_tab, st.form("quick_contact", clear_on_submit=True):
            c_name = st.text_input("Name")
            c_email = st.text_input("Email")
            c_role = st.text_input("Role (optional)")
            c_language = st.selectbox(
                "Preferred language (optional)",
                [""] + list(mts.LANGUAGES),
                format_func=lambda k: mts.LANGUAGES.get(k, "(none)"),
            )
            if st.form_submit_button("Add contact"):
                try:
                    new = directory.create_contact(
                        session, client, c_name, c_email, c_role, c_language
                    )
                    session.commit()
                    key = "send_contacts"
                    st.session_state[key] = [*st.session_state.get(key, []), new.id]
                    flash("success", f"Contact {new.name} added and selected.")
                    st.rerun()
                except ValueError as e:
                    session.rollback()
                    st.error(str(e))
        with project_tab, st.form("quick_project", clear_on_submit=True):
            p_name = st.text_input("Project name")
            p_code = st.text_input("Project code (used in the reference number)")
            p_values = {
                d.key: render_custom_field(d, key="quick")
                for d in custom_fields.list_definitions(session, "project")
            }
            if st.form_submit_button("Add project"):
                try:
                    new = directory.create_project(
                        session, client, p_name, p_code, "", p_values
                    )
                    session.commit()
                    st.session_state["send_project"] = new.id
                    flash("success", f"Project {new.name} added and selected.")
                    st.rerun()
                except ValueError as e:
                    session.rollback()
                    st.error(str(e))

    projects = directory.list_projects(session, scope)
    contacts = directory.list_contacts(session, scope)
    if not projects:
        st.info(
            "Add at least one project first (under **Clients, projects and "
            "contacts**, or with the box above)."
        )
        st.stop()
    col1, col2 = st.columns(2)
    project_labels = {p.id: p.name for p in projects}
    if st.session_state.get("send_project") not in project_labels:
        st.session_state.pop("send_project", None)
    project_id = col1.selectbox(
        "Project",
        list(project_labels),
        format_func=project_labels.get,
        key="send_project",
    )
    project = next(p for p in projects if p.id == project_id)
    contact_labels = {
        c.id: c.name + (f" ({c.role})" if c.role else "") + f" - {c.email}"
        for c in contacts
    }
    st.session_state["send_contacts"] = [
        i for i in st.session_state.get("send_contacts", []) if i in contact_labels
    ]
    output = st.radio(
        "What should happen",
        ["Email the PDF", "Only create the PDF"],
        horizontal=True,
        key="send_output",
        help="'Only create the PDF' saves it in the archive and the Send log, "
        "without sending any email.",
    )
    send_email = output == "Email the PDF"
    contact_ids = col2.multiselect(
        "To" if send_email else "Addressed to (optional)",
        list(contact_labels),
        format_func=contact_labels.get,
        key="send_contacts",
    )
    chosen = [c for c in contacts if c.id in contact_ids]

    # ---- what ----------------------------------------------------------------
    types = {t.id: t for t in mts.list_message_types(session)}
    if not types:
        st.info("Set up a message type first under **Message types**.")
        st.stop()
    type_id = st.selectbox(
        "Message type",
        list(types),
        format_func=lambda i: types[i].name,
        key="send_type",
    )
    mt = types[type_id]
    languages = mts.ready_languages(mt)
    if not languages:
        st.warning(
            "This message type is not ready to send yet:\n\n"
            + "\n".join(f"- {p}" for p in mts.check_message_type(mt))
        )
        st.stop()
    col3, col4 = st.columns(2)
    language = languages[0]
    if len(languages) > 1:
        wanted = {c.language for c in chosen}
        default_language = wanted.pop() if len(wanted) == 1 else ""
        language = col3.radio(
            "Language",
            languages,
            index=languages.index(default_language)
            if default_language in languages
            else 0,
            format_func=mts.LANGUAGES.get,
            horizontal=True,
            key=f"send_lang_{mt.id}_{default_language}",
        )
    date = (col4 if len(languages) > 1 else col3).date_input(
        "Date", value=dt.date.today(), format="DD/MM/YYYY"
    )
    official = st.radio(
        "Letter",
        ["Official (with stamp)", "Unofficial (no stamp)"],
        horizontal=True,
        key="send_official",
    ).startswith("Official")
    if official and not mts.has_stamp_switch(language):
        st.caption(
            "The letter template has no stamp switch, so the stamp is always shown. "
            "See Settings > Letter templates."
        )

    params = {}
    if mt.tracked_as_invoice:
        col5, col6 = st.columns(2)
        params["amount"] = col5.text_input("Amount", key=f"amount{nonce}_{mt.id}")
        due = col6.date_input(
            "Due date (optional)",
            value=None,
            format="DD/MM/YYYY",
            key=f"due{nonce}_{mt.id}",
        )
        params["due_date"] = due.isoformat() if due else ""
    cc = []
    if send_email:
        cc = _split_addresses(
            st.text_input(
                "CC (optional, comma separated)",
                value=", ".join(mts.default_cc_list(mt)),
                key=f"cc{nonce}_{mt.id}",
            )
        )

    draft = sending.Draft(
        client=client,
        project=project,
        message_type=mt,
        language=language,
        contacts=chosen,
        date=date,
        cc=cc,
        params=params,
        official=official,
        send_email=send_email,
    )
    try:
        suggested_ref = sending.suggested_ref(session, draft)
    except ValueError as e:
        st.warning(str(e))  # e.g. the client has no abbreviation
        st.stop()

    # ---- the letter text -----------------------------------------------------
    st.subheader("Letter")
    try:
        default_body = sending.render(session, draft, suggested_ref).body
    except ValueError as e:
        st.info(str(e))  # usually: the invoice amount is still empty
        st.stop()
    text = st.text_area(
        "Text (fixed for this message type; edit it here for this letter only)",
        value=default_body,
        height=200,
        key=f"body{nonce}_{mt.id}_{language}_{hash(default_body)}",
    )
    draft.body = None if text == default_body else text
    try:
        rendered = sending.render(session, draft, suggested_ref)
    except ValueError as e:
        st.info(str(e))
        st.stop()
    st.text_input("Subject", value=rendered.subject, disabled=True)
    st.caption(f"Reference number: {suggested_ref} (confirmed when you press Send)")

    # ---- preview and send ----------------------------------------------------
    fingerprint = sending.fingerprint(draft)
    if st.button("Preview PDF"):
        with st.spinner("Creating the PDF..."), tempfile.TemporaryDirectory() as tmp:
            try:
                _, files = sending.preview(session, draft, Path(tmp))
            except ValueError as e:
                st.error(str(e))
            else:
                st.session_state["preview"] = (
                    fingerprint,
                    files.pdf_path.read_bytes() if files.pdf_path else None,
                    files.pdf_error,
                )
    preview = st.session_state.get("preview")
    if preview and preview[0] == fingerprint:
        if preview[1]:
            st.download_button(
                "Open the preview PDF", preview[1], "preview.pdf", "application/pdf"
            )
        else:
            st.error(f"The PDF could not be created: {preview[2]}")

    allow_again = False
    if st.session_state.get("confirm_duplicate"):
        allow_again = st.checkbox("Send it again anyway")

    wants_send = False
    if send_email:
        # a real email goes to a real authority: show what will happen first
        if st.button("Send email", type="primary"):
            st.session_state["confirm_send"] = (fingerprint, suggested_ref)
        # tied to the reference too: if another tab used it, ask again
        if st.session_state.get("confirm_send") == (fingerprint, suggested_ref):
            with st.container(border=True):
                st.markdown("**Please check, then confirm**")
                st.markdown(
                    "\n".join(
                        f"- **{label}:** {_md(value)}"
                        for label, value in _summary(draft, suggested_ref, rendered)
                    )
                )
                yes, no = st.columns(2)
                wants_send = yes.button("Yes, send now", type="primary", key="send_yes")
                if no.button("Cancel", key="send_no"):
                    st.session_state.pop("confirm_send", None)
                    st.rerun()
    else:
        wants_send = st.button("Create PDF", type="primary")

    if wants_send:
        st.session_state.pop("confirm_send", None)
        with st.spinner("Sending..." if send_email else "Creating the PDF..."):
            try:
                doc = sending.send(session, draft, allow_duplicate=allow_again)
            except sending.DuplicateSendError as e:
                st.session_state["confirm_duplicate"] = True
                flash("error", str(e))
                st.rerun()
            except (ValueError, smtp.MissingPasswordError) as e:
                st.error(str(e))
                st.stop()
        st.session_state.pop("last_generated", None)
        if doc.status == "sent":
            flash("success", f"Sent. Reference {doc.ref}.")
        elif doc.status == "generated":
            st.session_state["last_generated"] = doc.id
            flash(
                "success",
                f"PDF created and archived (not emailed). Reference {doc.ref}.",
            )
        elif doc.status == "partial":
            flash(
                "error",
                f"Reference {doc.ref}: {doc.error}. It WAS delivered to the other "
                "recipients, so do not send it again to everyone.",
            )
        elif doc.status == "uncertain":
            flash("error", f"Reference {doc.ref}: {doc.error}")
        else:
            flash(
                "error",
                f"{'Not sent' if send_email else 'Not created'}: {doc.error} "
                f"Reference {doc.ref} was used and is marked as failed in the "
                "Send log.",
            )
        st.session_state["confirm_duplicate"] = False
        st.session_state.pop("_auto_backup_checked", None)  # back up soon if due
        st.session_state["nonce"] += 1
        st.rerun()
