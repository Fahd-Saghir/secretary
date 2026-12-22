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
    letter_style,
    rich_text,
    sending,
    smtp,
)
from secretary.services import message_types as mts
from secretary.services.directory import contact_label
from secretary.ui.common import (
    WORD_MIME,
    db,
    flash,
    render_custom_field,
    show_flash,
    word_bytes,
)
from secretary.ui.editor import letter_editor

st.title("Create a letter")
show_flash()
st.session_state.setdefault("nonce", 0)  # changing it clears the typed fields
nonce = st.session_state["nonce"]


def _md(text: str) -> str:
    """Escape text so that Streamlit's markdown shows it as typed."""
    return re.sub(r"([\\`*_{}\[\]()#+!|<>~$&-])", r"\\\1", text)


def _clear_contacts() -> None:
    """Contacts belong to one authority, so a new authority starts with none."""
    st.session_state.pop("send_contacts", None)


def _summary(draft, ref: str, rendered) -> list[tuple[str, str]]:
    rows = [
        ("Authority", draft.authority.name if draft.authority else ""),
        (
            "To",
            "; ".join(f"{contact_label(c)} <{c.email}>" for c in draft.contacts),
        ),
        ("CC", ", ".join(draft.cc) or "(none)"),
        ("Project", draft.project.name),
        ("Subject line", rendered.subject),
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
            word = word_bytes(archive.absolute(made.docx_file))
            if word:
                st.download_button(
                    "Download the Word file to edit",
                    word,
                    Path(made.docx_file).stem + ".docx",
                    WORD_MIME,
                    key="download_last_word",
                )

    # an authority (with its contact) or project added with the box below is
    # selected on the next run (it has to happen before the pickers are drawn)
    if pending := st.session_state.pop("_new_authority", None):
        authority_id, contact_id = pending
        st.session_state["send_authority"] = authority_id
        st.session_state["send_contacts"] = [contact_id] if contact_id else []
    if new_project := st.session_state.pop("_new_project", None):
        st.session_state["send_project"] = new_project

    # ---- 1. create the PDF, or send it by email ---------------------------------
    output = st.radio(
        "What do you want to do?",
        ["Send email with the PDF", "Only create the PDF"],
        horizontal=True,
        key="send_output",
        help="'Only create the PDF' saves it in the archive and the Send log, "
        "without sending any email.",
    )
    send_email = output == "Send email with the PDF"

    # ---- 2. date ---------------------------------------------------------------
    date = st.date_input("Date", value=dt.date.today(), format="DD/MM/YYYY")

    # ---- 3. authority, then its contacts (the client does not limit them) ------
    authorities = directory.list_authorities(session)
    authority = None
    if authorities:
        authority_names = {a.id: a.name for a in authorities}
        if st.session_state.get("send_authority") not in authority_names:
            st.session_state.pop("send_authority", None)
        authority_id = st.selectbox(
            "Authority",
            list(authority_names),
            index=None,
            placeholder="Choose an authority",
            format_func=authority_names.get,
            key="send_authority",
            on_change=_clear_contacts,
        )
        authority = next((a for a in authorities if a.id == authority_id), None)
    else:
        st.info("Add an authority first (with the box below).")
    contacts = directory.list_contacts(session, authority) if authority else []
    contact_labels = directory.contact_choices(contacts)
    st.session_state["send_contacts"] = [
        i for i in st.session_state.get("send_contacts", []) if i in contact_labels
    ]
    contact_ids = st.multiselect(
        "Contacts (to)" if send_email else "Contacts (addressed to, optional)",
        list(contact_labels),
        format_func=contact_labels.get,
        key="send_contacts",
        disabled=authority is None,
    )
    by_id = {c.id: c for c in contacts}
    chosen = [by_id[i] for i in contact_ids]  # in the order they were picked

    # ---- 4. project (every project) --------------------------------------------
    projects = directory.list_projects(session)
    project = None
    if projects:
        project_labels = {p.id: p.name for p in projects}
        if st.session_state.get("send_project") not in project_labels:
            st.session_state.pop("send_project", None)
        project_id = st.selectbox(
            "Project",
            list(project_labels),
            format_func=project_labels.get,
            key="send_project",
        )
        project = next(p for p in projects if p.id == project_id)
    else:
        st.info("Add at least one project first (with the box below).")

    # ---- add an authority or project without leaving this screen ---------------
    with st.expander("Add a new authority or project"):
        authority_tab, project_tab = st.tabs(["New authority", "New project"])
        with authority_tab, st.form("quick_authority", clear_on_submit=True):
            a_name = st.text_input("Authority name")
            a_address = st.text_area("Address (optional)")
            c_title = st.text_input("Contact title (e.g. Plan Drawer)")
            c_name = st.text_input("Contact name (optional)")
            c_email = st.text_input("Contact email (optional)")
            if st.form_submit_button("Add authority"):
                try:
                    new_authority = directory.create_authority(
                        session, a_name, a_address
                    )
                    new_contact = None
                    if any(v.strip() for v in (c_title, c_name, c_email)):
                        new_contact = directory.create_contact(
                            session, new_authority, c_title, c_name, c_email
                        )
                    session.commit()
                except ValueError as e:
                    session.rollback()
                    st.error(str(e))
                else:
                    st.session_state["_new_authority"] = (
                        new_authority.id,
                        new_contact.id if new_contact else None,
                    )
                    flash(
                        "success", f"Authority {new_authority.name} added and selected."
                    )
                    st.rerun()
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
                        session, None, p_name, p_code, "", p_values
                    )
                    session.commit()
                    st.session_state["_new_project"] = new.id
                    flash("success", f"Project {new.name} added and selected.")
                    st.rerun()
                except ValueError as e:
                    session.rollback()
                    st.error(str(e))
    if project is None:
        st.stop()

    # ---- 5. subject ------------------------------------------------------------
    types = {t.id: t for t in mts.list_message_types(session)}
    if not types:
        st.info("Set up a subject first under **Message types**.")
        st.stop()
    type_id = st.selectbox(
        "Subject",
        list(types),
        format_func=lambda i: types[i].name,
        key="send_type",
    )
    mt = types[type_id]
    languages = mts.ready_languages(mt)
    if not languages:
        st.warning(
            "This subject is not ready to send yet:\n\n"
            + "\n".join(f"- {p}" for p in mts.check_message_type(mt))
        )
        st.stop()

    # ---- the details that follow from those choices -----------------------------
    language = languages[0]
    if len(languages) > 1:
        language = st.radio(
            "Language",
            languages,
            format_func=mts.LANGUAGES.get,
            horizontal=True,
            key=f"send_lang_{mt.id}",
        )
    official = st.radio(
        "Letter",
        ["Official (with stamp)", "Unofficial (no stamp)"],
        horizontal=True,
        key="send_official",
    ).startswith("Official")
    if (
        official
        and not mts.has_stamp_switch(language)
        and not letter_style.has_app_stamp(language)
    ):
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

    # the client is only filed with the letter: it fills the client name and address
    # and names the archive folder, and never limits the contacts or projects
    clients = directory.list_clients(session)
    client_names = {0: "(no client)", **{c.id: c.name for c in clients}}
    linked = [c.id for c in project.clients if c.id in client_names]
    client_id = st.selectbox(
        "Client (optional)",
        list(client_names),
        format_func=client_names.get,
        index=list(client_names).index(linked[0]) if len(linked) == 1 else 0,
        key=f"send_client_{project.id}",
        help="Only fills the client name and address in the letter and names the "
        "archive folder. It does not limit the contacts or projects you can pick.",
    )
    client = next((c for c in clients if c.id == client_id), None)

    draft = sending.Draft(
        client=client,
        project=project,
        message_type=mt,
        language=language,
        authority=authority,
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
    st.caption(
        "Edit the text here for this letter only: new lines, bold, font size, "
        "lists, copy and paste. The subject's fixed text is not changed."
    )
    default_html = rich_text.from_text(default_body)
    editor_key = f"body{nonce}_{mt.id}_{language}_{hash(default_body)}"
    edited = letter_editor(
        default_html,
        key=editor_key,
        token=editor_key,
        rtl=language in mts.RTL_LANGUAGES,
    )
    if edited is not None:  # None: nothing changed yet
        cleaned = rich_text.clean_html(edited)
        if cleaned != rich_text.clean_html(default_html):
            draft.body_html = cleaned
    try:
        rendered = sending.render(session, draft, suggested_ref)
    except ValueError as e:
        st.info(str(e))
        st.stop()
    st.text_input("Subject line", value=rendered.subject, disabled=True)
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
                    word_bytes(files.docx_path),  # inside the temporary folder
                )
    preview = st.session_state.get("preview")
    if preview and preview[0] == fingerprint:
        if preview[1]:
            st.pdf(preview[1], height=640, key="preview_pdf")
            st.download_button(
                "Download the preview PDF", preview[1], "preview.pdf", "application/pdf"
            )
        else:
            st.error(f"The PDF could not be created: {preview[2]}")
        if preview[3]:
            st.download_button(
                "Download the Word file to edit",
                preview[3],
                "letter.docx",
                WORD_MIME,
                help="To change the letter by hand. Edits made in Word are not "
                "saved back here: print or send that file yourself.",
                key="download_preview_word",
            )
    elif preview:
        st.caption(
            "The letter changed since the last preview. Press Preview PDF again."
        )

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
