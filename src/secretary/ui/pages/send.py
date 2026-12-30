import datetime as dt
import tempfile
from pathlib import Path

import streamlit as st

from secretary.db.models import Document
from secretary.services import (
    archive,
    backup,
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
    show_flash,
    word_bytes,
)
from secretary.ui.editor import letter_editor

LETTER_CHOICE = "letter"
CHOICES = {
    LETTER_CHOICE: "Create an official letter",
    "email": "Send an email",
    "email_letter": "Send an email with an official letter",
}

st.title("Create a letter")
show_flash()
st.session_state.setdefault("nonce", 0)  # changing it clears the typed fields
nonce = st.session_state["nonce"]


with db() as session:
    if message := backup.warning(session):
        st.caption(f"⚠️ {message}")

    # the files made by the last "Download softcopy", ready to download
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

    # ---- the three choices (the email ones are switched off for now) -----------
    choice = st.session_state.get("send_choice", LETTER_CHOICE)
    if not sending.EMAIL_CHOICES_ENABLED:
        choice = LETTER_CHOICE  # whatever the session remembers
    for column, (key, label) in zip(st.columns(3), CHOICES.items(), strict=True):
        column.button(
            label,
            key=f"choice_{key}",
            type="primary" if key == choice else "secondary",
            icon=":material/check_circle:" if key == choice else None,
            disabled=key != LETTER_CHOICE and not sending.EMAIL_CHOICES_ENABLED,
            width="stretch",
            on_click=st.session_state.update,
            args=({"send_choice": key},),
        )
    if not sending.EMAIL_CHOICES_ENABLED:
        st.caption("Sending email is switched off for now.")
    if choice != LETTER_CHOICE:
        st.info("Sending email is not available yet.")
        st.stop()

    # ---- nothing to pick: point to the page where they are added ---------------
    recipients = directory.list_recipients(session)
    projects = directory.list_projects(session)
    if not recipients:
        st.info("Add a recipient first, on the **Projects and recipients** page.")
    if not projects:
        st.info("Add a project first, on the **Projects and recipients** page.")
    if not recipients or not projects:
        st.stop()

    # ---- 1. date ---------------------------------------------------------------
    date = st.date_input("Date", value=dt.date.today(), format="DD/MM/YYYY")

    # ---- 2. recipient (optional) --------------------------------------------------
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

    # ---- 3. project (every project) --------------------------------------------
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
        f"Reference number: {suggested_ref} (confirmed when you press Download softcopy)"
    )

    # ---- preview and create ----------------------------------------------------
    fingerprint = sending.fingerprint(draft)
    if st.button("Preview PDF", key="preview_letter"):
        st.session_state.pop("preview", None)  # never keep an older one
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
            st.pdf(preview[1], height=640, key="preview_pdf")
        else:
            st.error(f"The PDF could not be created: {preview[2]}")
    elif preview:
        st.caption(
            "The letter changed since the last preview. Press Preview PDF again."
        )

    allow_again = False
    if st.session_state.get("confirm_duplicate"):
        allow_again = st.checkbox("Create it again anyway")

    if st.button("Download softcopy", type="primary", key="download_softcopy"):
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
        st.session_state.pop("preview", None)  # its reference number is now taken
        if doc.status == "generated":
            st.session_state["last_generated"] = doc.id
            flash(
                "success",
                f"PDF created and archived. Reference {doc.ref}. "
                "The download buttons are at the top of the page.",
            )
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
