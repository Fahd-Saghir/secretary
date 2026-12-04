import tempfile
from pathlib import Path

import streamlit as st

from secretary.services import custom_fields, documents, refs
from secretary.services import message_types as mts
from secretary.ui.common import db, flash, show_flash

TYPE_LABELS = {
    "text": "Short text",
    "long_text": "Long text",
    "number": "Number",
    "date": "Date",
    "dropdown": "Dropdown",
}
STANDARD_HELP = (
    "`{{ ref }}`  `{{ date }}`  `{{ date_long }}`  `{{ date_iso }}`  "
    "`{{ subject }}`  `{{ body }}`  `{{ client.name }}`  `{{ client.abbreviation }}`  "
    "`{{ project.name }}`  `{{ project.code }}`  `{{ contact.name }}`  "
    "`{{ contact.email }}`  `{{ contact.role }}`"
)

st.title("Message types")
st.caption(
    "Define each kind of email: its Word template, email text and the extra "
    "fields to fill in when sending."
)
show_flash()


def _fail(session, error: Exception) -> None:
    session.rollback()
    st.error(str(error))


with db() as session:
    # ---- create -------------------------------------------------------------
    with st.expander("Add a message type"), st.form("add_type", clear_on_submit=True):
        name = st.text_input("Name", placeholder="e.g. NOC, Invoice, Payment request")
        col1, col2 = st.columns(2)
        category = col1.selectbox(
            "Category", list(mts.CATEGORIES), format_func=mts.CATEGORIES.get
        )
        body_mode = col2.selectbox(
            "Email body", list(mts.BODY_MODES), index=1, format_func=mts.BODY_MODES.get
        )
        col3, col4 = st.columns(2)
        primary = col3.selectbox(
            "Language", list(mts.LANGUAGES), format_func=mts.LANGUAGES.get
        )
        secondary = col4.selectbox(
            "Second language (optional)",
            [""] + list(mts.LANGUAGES),
            format_func=lambda x: mts.LANGUAGES.get(x, "(none)"),
        )
        if st.form_submit_button("Add message type"):
            try:
                mts.create_message_type(
                    session, name, category, body_mode, primary, secondary
                )
                session.commit()
                flash("success", f"Message type '{name.strip()}' added.")
                st.rerun()
            except ValueError as e:
                _fail(session, e)

    show_archived = st.checkbox("Show archived")
    types = mts.list_message_types(session, include_archived=show_archived)
    if not types:
        st.info("No message types yet. Add one above.")
        st.stop()

    labels = {t.id: t.name + (" (archived)" if t.archived else "") for t in types}
    type_id = st.selectbox("Message type", list(labels), format_func=labels.get)
    mt = next(t for t in types if t.id == type_id)

    problems = mts.check_message_type(session, mt)
    if problems:
        st.warning("Not ready to send yet:\n\n" + "\n".join(f"- {p}" for p in problems))
    else:
        st.success("Ready to send.")

    # ---- details ------------------------------------------------------------
    st.subheader("Details")
    with st.form(f"details_{mt.id}"):
        d_name = st.text_input("Name", value=mt.name)
        col1, col2 = st.columns(2)
        d_category = col1.selectbox(
            "Category",
            list(mts.CATEGORIES),
            index=list(mts.CATEGORIES).index(mt.category),
            format_func=mts.CATEGORIES.get,
        )
        d_body_mode = col2.selectbox(
            "Email body",
            list(mts.BODY_MODES),
            index=list(mts.BODY_MODES).index(mt.body_mode),
            format_func=mts.BODY_MODES.get,
        )
        d_cc = st.text_input(
            "Default CC (comma separated)", value=mt.default_cc, key=f"cc_{mt.id}"
        )
        col_a, col_b = st.columns(2)
        save = col_a.form_submit_button("Save details")
        toggle = col_b.form_submit_button(
            "Restore" if mt.archived else "Archive message type"
        )
    try:
        if save:
            mts.update_message_type(session, mt, d_name, d_category, d_body_mode, d_cc)
            session.commit()
            flash("success", "Details saved.")
            st.rerun()
        if toggle:
            mts.set_archived(session, mt, not mt.archived)
            session.commit()
            flash("success", "Message type updated.")
            st.rerun()
    except ValueError as e:
        _fail(session, e)

    # ---- fields -------------------------------------------------------------
    st.subheader("Fields to fill in when sending")
    st.caption(
        "Always available: reference number, date, client, project and contact. "
        "Add your own below; each becomes a placeholder like `{{ amount }}`."
    )
    fields = mts.list_fields(session, mt)
    for i, f in enumerate(fields):
        cols = st.columns([4, 2, 1, 1, 1])
        cols[0].markdown(f"**{f.label}**  \n`{{{{ {f.key} }}}}`")
        cols[1].write(TYPE_LABELS[f.field_type] + (" - required" if f.required else ""))
        if cols[2].button("Up", key=f"fup_{f.id}", disabled=i == 0):
            custom_fields.move_definition(session, f, -1)
            session.commit()
            st.rerun()
        if cols[3].button("Down", key=f"fdown_{f.id}", disabled=i == len(fields) - 1):
            custom_fields.move_definition(session, f, 1)
            session.commit()
            st.rerun()
        if cols[4].button("Delete", key=f"fdel_{f.id}"):
            try:
                mts.delete_field(session, mt, f)
                session.commit()
                flash("success", f"Field '{f.label}' deleted.")
                st.rerun()
            except ValueError as e:
                _fail(session, e)
    if not fields:
        st.caption("No custom fields yet.")

    with (
        st.expander("Add a field"),
        st.form(f"add_field_{mt.id}", clear_on_submit=True),
    ):
        f_label = st.text_input("Label", help="e.g. Amount, Work description")
        f_type = st.selectbox("Type", list(TYPE_LABELS), format_func=TYPE_LABELS.get)
        f_options = st.text_area("Dropdown options (one per line)")
        f_default = st.text_input("Default value")
        f_required = st.checkbox("Required")
        if st.form_submit_button("Add field"):
            try:
                mts.add_field(
                    session,
                    mt,
                    f_label,
                    f_type,
                    required=f_required,
                    default=f_default,
                    options=f_options.splitlines(),
                )
                session.commit()
                flash("success", f"Field '{f_label.strip()}' added.")
                st.rerun()
            except ValueError as e:
                _fail(session, e)

    # ---- invoice tracking ---------------------------------------------------
    st.subheader("Invoice tracking")
    number_keys = [f.key for f in fields if f.field_type == "number"]
    date_keys = [f.key for f in fields if f.field_type == "date"]
    with st.form(f"invoice_{mt.id}"):
        tracked = st.checkbox(
            "Track as an invoice (unpaid / paid / overdue)", value=mt.tracked_as_invoice
        )
        amount_key = st.selectbox(
            "Field holding the amount",
            number_keys or [""],
            index=number_keys.index(mt.amount_field_key)
            if mt.amount_field_key in number_keys
            else 0,
        )
        due_options = [""] + date_keys
        due_key = st.selectbox(
            "Field holding the due date (optional)",
            due_options,
            index=due_options.index(mt.due_date_field_key)
            if mt.due_date_field_key in due_options
            else 0,
            format_func=lambda x: x or "(none)",
        )
        if st.form_submit_button("Save tracking"):
            try:
                mts.set_invoice_tracking(session, mt, tracked, amount_key, due_key)
                session.commit()
                flash("success", "Invoice tracking saved.")
                st.rerun()
            except ValueError as e:
                _fail(session, e)
    if not number_keys:
        st.caption("Add a Number field above to use as the invoice amount.")

    # ---- reference number --------------------------------------------------
    st.subheader("Reference number")
    st.caption(
        "Fixed text plus tokens: `{client}` client abbreviation, `{type}` type number, "
        "`{yyyy}` `{yy}` `{mm}` `{dd}` date parts, `{seq}` or `{seq:4}` the running "
        "number (zero-padded). Leave empty for the default."
    )
    with st.form(f"ref_{mt.id}"):
        r_format = st.text_input(
            "Format", value=mt.ref_format, placeholder="e.g. {client}-{yyyy}-{seq:3}"
        )
        r_scope = st.selectbox(
            "Numbering",
            list(refs.SCOPES),
            index=list(refs.SCOPES).index(mt.ref_scope),
            format_func=refs.SCOPES.get,
        )
        if st.form_submit_button("Save reference format"):
            try:
                mts.set_ref_format(session, mt, r_format, r_scope)
                session.commit()
                flash("success", "Reference format saved.")
                st.rerun()
            except ValueError as e:
                _fail(session, e)
    st.caption(
        f"Example: {refs.example(mt.ref_format, mt.ref_scope)}. Changing the format "
        "does not change numbers already used; the running number carries on and "
        "skips any reference that already exists."
    )

    # ---- languages ----------------------------------------------------------
    st.subheader("Templates and email text")
    st.caption("Placeholders you can use in the Word file and the email text:")
    custom_help = "  ".join(f"`{{{{ {f.key} }}}}`" for f in fields)
    st.markdown(STANDARD_HELP + ("  " + custom_help if custom_help else ""))

    if len(mt.templates) < 2:
        free = [k for k in mts.LANGUAGES if all(t.language != k for t in mt.templates)]
        if st.button(f"Add second language ({mts.LANGUAGES[free[0]]})"):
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
            path = mts.template_path(template)
            if path and path.exists():
                st.success(f"Word template uploaded ({path.name}).")
            else:
                st.warning("No Word template uploaded yet.")
            upload = st.file_uploader(
                "Upload Word template (.docx)",
                type=["docx"],
                key=f"up_{template.id}",
            )
            if upload is not None and st.button(
                "Use this file", key=f"use_{template.id}"
            ):
                try:
                    used = mts.store_template_file(session, template, upload.getvalue())
                    session.commit()
                    unknown = used - mts.allowed_placeholders(session, mt)
                    flash(
                        "success",
                        "Template saved."
                        + (
                            f" Unknown placeholders: {', '.join(sorted(unknown))}."
                            if unknown
                            else ""
                        ),
                    )
                    st.rerun()
                except ValueError as e:
                    _fail(session, e)

            with st.form(f"texts_{template.id}"):
                subject = st.text_input(
                    "Email subject",
                    value=template.subject_template,
                    key=f"subj_{template.id}",
                )
                body = st.text_area(
                    "Email body"
                    + (" (default text)" if mt.body_mode == "editable" else ""),
                    value=template.body_template,
                    height=180,
                    key=f"body_{template.id}",
                )
                if st.form_submit_button("Save text"):
                    try:
                        mts.update_template_texts(session, template, subject, body)
                        session.commit()
                        flash("success", "Email text saved.")
                        st.rerun()
                    except ValueError as e:
                        _fail(session, e)

            if st.button("Test render with sample data", key=f"test_{template.id}"):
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
                    st.download_button(
                        "Download Word file",
                        docx_bytes,
                        file_name="test.docx",
                        key=f"dl_docx_{template.id}",
                    )
                    if pdf_bytes:
                        st.download_button(
                            "Download PDF",
                            pdf_bytes,
                            file_name="test.pdf",
                            key=f"dl_pdf_{template.id}",
                        )
                    else:
                        st.warning(f"PDF not created: {files.pdf_error}")
