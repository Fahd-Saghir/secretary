import tempfile
from pathlib import Path

import streamlit as st

from secretary.services import documents, refs
from secretary.services import message_types as mts
from secretary.ui.common import db, flash, show_flash

PLACEHOLDERS = [
    ("ref", "Reference number"),
    ("date", "Date as 04/12/2026"),
    ("date_long", "Date as 4 December 2026"),
    ("date_iso", "Date as 2026-12-04"),
    ("client.name", "Client name"),
    ("client.address", "Client address lines"),
    ("project.name", "Project name"),
    ("project.code", "Project code"),
    ("contact.name", "First contact's name"),
    ("contact.role", "First contact's role"),
]
INVOICE_PLACEHOLDERS = [("amount", "Invoice amount"), ("due_date", "Due date")]
REF_TOKENS = [
    ("{client}", "Client abbreviation"),
    ("{type}", "Message type number"),
    ("{yyyy} {yy} {mm} {dd}", "Parts of the date"),
    ("{seq} or {seq:4}", "Running number (zero-padded to 4)"),
]

st.title("Message types")
st.caption(
    "A message type is one kind of letter with a fixed subject and text. When "
    "sending you only choose the date (and the amount, for invoices)."
)
show_flash()


def _fail(session, error: Exception) -> None:
    session.rollback()
    st.error(str(error))


def _table(rows: list[tuple[str, str]], wrap: str = "{{ %s }}") -> str:
    lines = ["| Write this | It becomes |", "|---|---|"]
    lines += [f"| `{wrap % key}` | {meaning} |" for key, meaning in rows]
    return "\n".join(lines)


@st.dialog("New message type")
def _new_type_dialog() -> None:
    name = st.text_input("Name", placeholder="e.g. Completion of works, Invoice")
    primary = st.selectbox(
        "Language", list(mts.LANGUAGES), format_func=mts.LANGUAGES.get
    )
    secondary = ""
    if st.checkbox("Also offer a second language"):
        others = [k for k in mts.LANGUAGES if k != primary]
        secondary = st.selectbox(
            "Second language", others, format_func=mts.LANGUAGES.get
        )
    invoice = st.checkbox("This is an invoice (asks for an amount and due date)")
    if st.button("Create", type="primary"):
        with db() as session:
            try:
                created = mts.create_message_type(
                    session, name, primary, secondary, invoice
                )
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

    problems = mts.check_message_type(mt)
    if problems:
        st.warning(
            "**Not ready to send yet**\n\n" + "\n".join(f"- {p}" for p in problems),
            icon=":material/warning:",
        )
    else:
        st.success("Ready to send.", icon=":material/check_circle:")

    # ---- details ----------------------------------------------------------------
    with st.form(f"details_{mt.id}", border=False):
        d_name = st.text_input("Name", value=mt.name)
        d_cc = st.text_input(
            "Always copy these addresses (comma separated)",
            value=mt.default_cc,
            key=f"cc_{mt.id}",
        )
        d_invoice = st.checkbox(
            "This is an invoice (asks for an amount and due date, and is tracked "
            "as unpaid, paid or overdue)",
            value=mt.tracked_as_invoice,
        )
        if st.form_submit_button("Save", type="primary"):
            try:
                mts.update_message_type(session, mt, d_name, d_cc, d_invoice)
                session.commit()
                flash("success", "Saved.")
                st.rerun()
            except ValueError as e:
                _fail(session, e)

    # ---- subject and text per language ------------------------------------------
    st.subheader("Subject and text")
    with st.expander("Placeholders you can use"):
        rows = PLACEHOLDERS + (INVOICE_PLACEHOLDERS if mt.tracked_as_invoice else [])
        st.markdown(_table(rows))
        st.caption(
            "The Word letter itself (letterhead, stamp, layout) is set once under "
            "**Settings**. Project fields are available as `{{ project.field_key }}`."
        )
    if len(mt.templates) < 2:
        free = [k for k in mts.LANGUAGES if all(t.language != k for t in mt.templates)]
        if st.button(
            f"Add a second language ({mts.LANGUAGES[free[0]]})",
            icon=":material/translate:",
        ):
            try:
                mts.add_secondary_language(session, mt, free[0])
                session.commit()
                st.rerun()
            except ValueError as e:
                _fail(session, e)

    tabs = st.tabs(
        [
            mts.LANGUAGES[t.language] + (" (main)" if t.is_primary else "")
            for t in mt.templates
        ]
    )
    for tab, template in zip(tabs, mt.templates, strict=True):
        with tab:
            with st.form(f"texts_{template.id}", border=False):
                subject = st.text_input(
                    "Subject",
                    value=template.subject_template,
                    key=f"subj_{template.id}",
                )
                body = st.text_area(
                    "Text (can still be edited when sending)",
                    value=template.body_template,
                    height=220,
                    key=f"body_{template.id}",
                )
                if st.form_submit_button("Save text", type="primary"):
                    try:
                        mts.update_template_texts(session, template, subject, body)
                        session.commit()
                        flash("success", "Saved.")
                        st.rerun()
                    except ValueError as e:
                        _fail(session, e)

            if st.button(
                "Test with sample data",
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
                        pdf_bytes = (
                            files.pdf_path.read_bytes() if files.pdf_path else None
                        )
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

    # ---- reference number --------------------------------------------------------
    st.subheader("Reference number")
    r_format = st.text_input(
        "Format",
        value=mt.ref_format,
        placeholder="Leave empty for the default, e.g. {client}-{yyyy}-{seq:3}",
        key=f"rf_{mt.id}",
    )
    r_scope = st.selectbox(
        "Numbering",
        list(refs.SCOPES),
        index=list(refs.SCOPES).index(mt.ref_scope),
        format_func=refs.SCOPES.get,
        key=f"rs_{mt.id}",
    )
    try:
        st.info(f"Example: **{refs.example(r_format, r_scope)}**")
        valid_format = True
    except ValueError as e:
        st.error(str(e))
        valid_format = False
    with st.expander("What can I write in the format?"):
        st.markdown(_table(REF_TOKENS, wrap="%s"))
        st.caption(
            "Changing the format does not change numbers already used. The running "
            "number carries on and skips any reference that already exists."
        )
    if st.button("Save reference format", disabled=not valid_format, type="primary"):
        try:
            mts.set_ref_format(session, mt, r_format, r_scope)
            session.commit()
            flash("success", "Reference format saved.")
            st.rerun()
        except ValueError as e:
            _fail(session, e)

    if st.button(
        "Restore" if mt.archived else "Archive this message type",
        icon=":material/inventory_2:",
    ):
        mts.set_archived(session, mt, not mt.archived)
        session.commit()
        flash("success", "Message type updated.")
        st.rerun()
