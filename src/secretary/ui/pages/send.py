import datetime as dt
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
)
from secretary.services import message_types as mts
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


with db() as session:
    if message := backup.warning(session):
        st.caption(f"⚠️ {message}")

    # the PDF made by the last "Create PDF", ready to download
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

    # a recipient or project added with the box below is selected on the next
    # run (it has to happen before the pickers are drawn)
    if new_recipient := st.session_state.pop("_new_recipient", None):
        st.session_state["send_recipient"] = new_recipient
    if new_project := st.session_state.pop("_new_project", None):
        st.session_state["send_project"] = new_project

    # ---- 1. date ---------------------------------------------------------------
    date = st.date_input("Date", value=dt.date.today(), format="DD/MM/YYYY")

    # ---- 2. recipient (optional) --------------------------------------------------
    recipients = directory.list_recipients(session)
    recipient = None
    if recipients:
        recipient_names = {r.id: r.name for r in recipients}
        if st.session_state.get("send_recipient") not in recipient_names:
            st.session_state.pop("send_recipient", None)
        recipient_id = st.selectbox(
            "Recipient",
            list(recipient_names),
            index=None,
            placeholder="Choose a recipient",
            format_func=recipient_names.get,
            key="send_recipient",
        )
        recipient = next((r for r in recipients if r.id == recipient_id), None)
    else:
        st.info("Add a recipient first (with the box below).")

    # ---- 3. project (every project) --------------------------------------------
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

    # ---- add a recipient or project without leaving this screen ----------------
    with st.expander("Add a new recipient or project"):
        recipient_tab, project_tab = st.tabs(["New recipient", "New project"])
        with recipient_tab, st.form("quick_recipient", clear_on_submit=True):
            r_name = st.text_input("Recipient name")
            r_address = st.text_area("Address (optional)")
            if st.form_submit_button("Add recipient"):
                try:
                    new_recipient = directory.create_recipient(
                        session, r_name, r_address
                    )
                    session.commit()
                except ValueError as e:
                    session.rollback()
                    st.error(str(e))
                else:
                    st.session_state["_new_recipient"] = new_recipient.id
                    flash(
                        "success", f"Recipient {new_recipient.name} added and selected."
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
                        session, p_name, p_code, "", p_values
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

    # ---- 4. subject ------------------------------------------------------------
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

    draft = sending.Draft(
        project=project,
        message_type=mt,
        language=language,
        date=date,
        recipient=recipient,
        params=params,
        official=official,
        send_email=False,
    )
    try:
        suggested_ref = sending.suggested_ref(session, draft)
    except ValueError as e:
        st.warning(str(e))  # e.g. the project has no code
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
    st.caption(
        f"Reference number: {suggested_ref} (confirmed when you press Create PDF)"
    )

    # ---- preview and create ----------------------------------------------------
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
        allow_again = st.checkbox("Create it again anyway")

    wants_create = st.button("Create PDF", type="primary")

    if wants_create:
        with st.spinner("Creating the PDF..."):
            try:
                doc = sending.send(session, draft, allow_duplicate=allow_again)
            except sending.DuplicateSendError as e:
                st.session_state["confirm_duplicate"] = True
                flash("error", str(e))
                st.rerun()
            except ValueError as e:
                st.error(str(e))
                st.stop()
        st.session_state.pop("last_generated", None)
        if doc.status == "generated":
            st.session_state["last_generated"] = doc.id
            flash("success", f"PDF created and archived. Reference {doc.ref}.")
        else:
            flash(
                "error",
                f"Not created: {doc.error} Reference {doc.ref} was used and is "
                "marked as failed in the Send log.",
            )
        st.session_state["confirm_duplicate"] = False
        st.session_state.pop("_auto_backup_checked", None)  # back up soon if due
        st.session_state["nonce"] += 1
        st.rerun()
