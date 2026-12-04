import datetime as dt
import tempfile
from pathlib import Path

import streamlit as st

from secretary.services import directory, sending, smtp
from secretary.services import message_types as mts
from secretary.ui.common import db, flash, render_custom_field, show_flash

st.title("Send")
show_flash()
st.session_state.setdefault("nonce", 0)  # changing it clears the typed fields
nonce = st.session_state["nonce"]


def _split_addresses(text: str) -> list[str]:
    return [a.strip() for a in text.replace(";", ",").split(",") if a.strip()]


with db() as session:
    # ---- who -----------------------------------------------------------------
    clients = directory.list_clients(session)
    if not clients:
        st.info("Add a client first under **Clients and contacts**.")
        st.stop()
    client_names = {c.id: c.name for c in clients}
    client = next(
        c
        for c in clients
        if c.id
        == st.selectbox("Client", list(client_names), format_func=client_names.get)
    )

    projects = directory.list_projects(session, client)
    contacts = directory.list_contacts(session, client)
    if not projects or not contacts:
        st.info("This client needs at least one project and one contact.")
        st.stop()
    col1, col2 = st.columns(2)
    project_id = col1.selectbox(
        "Project",
        [p.id for p in projects],
        format_func={p.id: p.name for p in projects}.get,
        key=f"send_project_{client.id}",
    )
    project = next(p for p in projects if p.id == project_id)
    contact_labels = {
        c.id: c.name + (f" ({c.role})" if c.role else "") + f" - {c.email}"
        for c in contacts
    }
    contact_ids = col2.multiselect(
        "To",
        list(contact_labels),
        format_func=contact_labels.get,
        key=f"send_contacts_{client.id}",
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
    languages = mts.ready_languages(session, mt)
    if not languages:
        st.warning(
            "This message type is not ready to send yet:\n\n"
            + "\n".join(f"- {p}" for p in mts.check_message_type(session, mt))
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
    date = col4.date_input("Date", value=dt.date.today(), format="DD/MM/YYYY")

    fields = mts.list_fields(session, mt)
    params = {f.key: render_custom_field(f, key=f"p{nonce}_{mt.id}") for f in fields}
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
    )
    try:
        suggested_ref = sending.suggested_ref(session, draft)
    except ValueError as e:
        st.warning(str(e))  # e.g. the client has no abbreviation
        st.stop()

    # ---- the email text ------------------------------------------------------
    st.subheader("Email")
    default_body = ""
    if mt.body_mode != "free":
        try:
            default_body = sending.render(session, draft, suggested_ref).body
        except ValueError as e:
            st.info(str(e))  # usually: a required field is still empty
            st.stop()
    text = st.text_area(
        "Email text",
        value=default_body,
        height=200,
        disabled=mt.body_mode == "fixed",
        key=f"body{nonce}_{mt.id}_{language}_{hash(default_body)}",
    )
    if mt.body_mode != "fixed":
        draft.body = (
            None if text == default_body and mt.body_mode == "editable" else text
        )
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

    if st.button("Send", type="primary"):
        with st.spinner("Sending..."):
            try:
                doc = sending.send(session, draft, allow_duplicate=allow_again)
            except sending.DuplicateSendError as e:
                st.session_state["confirm_duplicate"] = True
                flash("error", str(e))
                st.rerun()
            except (ValueError, smtp.MissingPasswordError) as e:
                st.error(str(e))
                st.stop()
        if doc.status == "sent":
            flash("success", f"Sent. Reference {doc.ref}.")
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
                f"Not sent: {doc.error} Reference {doc.ref} was used and is "
                "marked as failed in the Send log.",
            )
        st.session_state["confirm_duplicate"] = False
        st.session_state["nonce"] += 1
        st.rerun()
