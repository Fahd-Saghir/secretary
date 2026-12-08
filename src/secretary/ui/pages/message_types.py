import tempfile
from pathlib import Path

import streamlit as st

from secretary.services import documents
from secretary.services import message_types as mts
from secretary.ui.common import db, flash, show_flash

PLACEHOLDERS = [
    ("ref", "Reference number"),
    ("date", "Date as 04/12/2026"),
    ("date_long", "Date as 4 December 2026"),
    ("client.name", "Client name"),
    ("project.name", "Project name"),
    ("project.code", "Project code"),
    ("contact.name", "First contact's name"),
    ("contact.role", "First contact's role"),
]
INVOICE_PLACEHOLDERS = [("amount", "Invoice amount"), ("due_date", "Due date")]

st.title("Message types")
st.caption(
    "Every letter has the same layout. A message type is just its subject and "
    "text, in English and/or Arabic."
)
show_flash()


def _fail(session, error: Exception) -> None:
    session.rollback()
    st.error(str(error))


@st.dialog("New message type")
def _new_type_dialog() -> None:
    name = st.text_input("Name", placeholder="e.g. Completion of works, Invoice")
    if st.button("Create", type="primary"):
        with db() as session:
            try:
                created = mts.create_message_type(session, name, "en", "ar")
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
            st.session_state["mt_new_focus"] = created.id
            flash(
                "success", f"'{created.name}' created. Now write its subject and text."
            )
        st.rerun()


if "mt_new_focus" in st.session_state:  # set before the picker is drawn
    st.session_state["mt_pick"] = st.session_state.pop("mt_new_focus")

with db() as session:
    top = st.columns([4, 2, 2], vertical_alignment="bottom")
    show_archived = top[2].toggle("Show archived")
    types = mts.list_message_types(session, include_archived=show_archived)
    if top[1].button("New message type", icon=":material/add:", type="primary"):
        _new_type_dialog()
    if not types:
        st.info("No message types yet. Press **New message type** to create one.")
        st.stop()

    labels = {t.id: t.name + (" (archived)" if t.archived else "") for t in types}
    if st.session_state.get("mt_pick") not in labels:
        st.session_state.pop("mt_pick", None)
    type_id = top[0].selectbox(
        "Message type", list(labels), format_func=labels.get, key="mt_pick"
    )
    mt = next(t for t in types if t.id == type_id)

    ready = mts.ready_languages(mt)
    if ready:
        st.success(
            "Ready to send in: " + ", ".join(mts.LANGUAGES[k] for k in ready),
            icon=":material/check_circle:",
        )
    else:
        st.warning(
            "**Not ready to send yet**\n\n"
            + "\n".join(f"- {p}" for p in mts.check_message_type(mt)),
            icon=":material/warning:",
        )

    if len(mt.templates) < 2:  # older types were created with one language
        free = [k for k in mts.LANGUAGES if all(t.language != k for t in mt.templates)]
        if st.button(f"Add {mts.LANGUAGES[free[0]]}", icon=":material/translate:"):
            mts.add_secondary_language(session, mt, free[0])
            session.commit()
            st.rerun()

    # ---- everything on one form ------------------------------------------------
    with st.form(f"type_{mt.id}", border=False):
        d_name = st.text_input("Name", value=mt.name)
        columns = st.columns(len(mt.templates))
        entered = {}
        for column, template in zip(columns, mt.templates, strict=True):
            with column:
                st.markdown(f"**{mts.LANGUAGES[template.language]}**")
                entered[template.id] = (
                    st.text_input(
                        "Subject",
                        value=template.subject_template,
                        key=f"subj_{template.id}",
                    ),
                    st.text_area(
                        "Text (can still be edited when sending)",
                        value=template.body_template,
                        height=240,
                        key=f"body_{template.id}",
                    ),
                )
        with st.expander("Placeholders you can use in the subject and text"):
            rows = PLACEHOLDERS + (
                INVOICE_PLACEHOLDERS if mt.tracked_as_invoice else []
            )
            st.markdown(
                "\n".join(
                    ["| Write this | It becomes |", "|---|---|"]
                    + [f"| `{{{{ {key} }}}}` | {meaning} |" for key, meaning in rows]
                )
            )
        with st.expander("More options"):
            d_cc = st.text_input(
                "Always copy these addresses (comma separated)",
                value=mt.default_cc,
                key=f"cc_{mt.id}",
            )
            d_invoice = st.checkbox(
                "This is an invoice (asks for an amount and due date, and is "
                "tracked as unpaid, paid or overdue)",
                value=mt.tracked_as_invoice,
            )
        if st.form_submit_button("Save", type="primary"):
            try:
                mts.update_message_type(session, mt, d_name, d_cc, d_invoice)
                for template in mt.templates:
                    subject, body = entered[template.id]
                    mts.update_template_texts(session, template, subject, body)
                session.commit()
                flash("success", "Saved.")
                st.rerun()
            except ValueError as e:
                _fail(session, e)

    # ---- test render -------------------------------------------------------------
    st.subheader("Try it")
    for template in mt.templates:
        if not template.subject_template.strip():
            continue
        if st.button(
            f"Test {mts.LANGUAGES[template.language]} with sample data",
            icon=":material/play_arrow:",
            key=f"test_{template.id}",
        ):
            with tempfile.TemporaryDirectory(prefix="secretary_test_") as tmp:
                try:
                    result = mts.render_sample(session, mt, template, Path(tmp))
                except documents.RenderError as e:
                    st.error(str(e))
                    result = None
                else:  # read the files before the folder is removed
                    files = result.files
                    docx_bytes = files.docx_path.read_bytes()
                    pdf_bytes = files.pdf_path.read_bytes() if files.pdf_path else None
            if result:
                st.markdown(f"**Subject:** {result.subject}")
                st.text(result.body)
                d1, d2 = st.columns(2)
                d1.download_button(
                    f"Download {files.docx_path.suffix[1:].upper()} file",
                    docx_bytes,
                    file_name=files.docx_path.name,
                    key=f"dl_docx_{template.id}",
                )
                if pdf_bytes:
                    d2.download_button(
                        "Download PDF",
                        pdf_bytes,
                        file_name="test.pdf",
                        key=f"dl_pdf_{template.id}",
                    )
                else:
                    st.warning(f"PDF not created: {files.pdf_error}")

    if st.button(
        "Restore" if mt.archived else "Archive this message type",
        icon=":material/inventory_2:",
    ):
        mts.set_archived(session, mt, not mt.archived)
        session.commit()
        flash("success", "Message type updated.")
        st.rerun()
