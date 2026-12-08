import streamlit as st

from secretary.db.models import Client, Contact, Project
from secretary.services import custom_fields, directory, transfer
from secretary.ui.common import (
    confirm_delete,
    db,
    flash,
    render_custom_field,
    show_flash,
)

LANGUAGES = ["", "en", "ar"]
LANGUAGE_NAMES = {"": "(none)", "en": "English", "ar": "Arabic"}

st.title("Clients and projects")
show_flash()


def _fail(session, error: Exception) -> None:
    session.rollback()
    st.error(str(error))


def _picked(event, records: list):
    """The record whose table row is selected, if any."""
    rows = event.selection.rows
    return records[rows[0]] if rows and rows[0] < len(records) else None


# ---- dialogs: adding things ---------------------------------------------------


@st.dialog("New client")
def _new_client_dialog() -> None:
    name = st.text_input("Company name")
    abbreviation = st.text_input(
        "Abbreviation (optional)", help="Short code, e.g. ACME"
    )
    address = st.text_area(
        "Address lines (printed under the name in letters)",
        help="e.g. city, country, department - one per line",
    )
    notes = st.text_area("Notes")
    if st.button("Add client", type="primary"):
        with db() as session:
            try:
                created = directory.create_client(
                    session, name, abbreviation, notes, address
                )
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
            st.session_state["client_new_focus"] = created.id
            flash("success", f"Client '{created.name}' added.")
        st.rerun()


@st.dialog("New contact")
def _new_contact_dialog(client_id: int) -> None:
    name = st.text_input("Name")
    email = st.text_input("Email")
    role = st.text_input("Role (e.g. Project Engineer)")
    language = st.selectbox(
        "Preferred language", LANGUAGES, format_func=LANGUAGE_NAMES.get
    )
    if st.button("Add contact", type="primary"):
        with db() as session:
            try:
                directory.create_contact(
                    session, session.get(Client, client_id), name, email, role, language
                )
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
        flash("success", f"Contact '{name.strip()}' added.")
        st.rerun()


@st.dialog("New project")
def _new_project_dialog(client_id: int) -> None:
    with db() as session:
        definitions = custom_fields.list_definitions(session, "project")
        name = st.text_input("Project name")
        code = st.text_input(
            "Project code",
            help="Used in the reference number: SRM/<code>/<number>. Letters, digits, - _ .",
        )
        notes = st.text_area("Notes")
        raw = {
            d.key: render_custom_field(d, key=f"new_{client_id}") for d in definitions
        }
        if st.button("Add project", type="primary"):
            try:
                values = custom_fields.normalize_values(definitions, raw)
                directory.create_project(
                    session, session.get(Client, client_id), name, code, notes, values
                )
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
            flash("success", f"Project '{name.strip()}' added.")
            st.rerun()


# ---- pick a client --------------------------------------------------------------
if "client_new_focus" in st.session_state:  # set before the picker is drawn
    st.session_state["client_pick"] = st.session_state.pop("client_new_focus")

with db() as session:
    top = st.columns([4, 2, 2], vertical_alignment="bottom")
    show_archived = top[2].toggle("Show archived")
    clients = directory.list_clients(session, include_archived=show_archived)
    if top[1].button("New client", icon=":material/add:", type="primary"):
        _new_client_dialog()

    if not clients:
        st.info("No clients yet. Press **New client** or import an Excel file below.")
    else:
        labels = {c.id: c.name + (" (archived)" if c.archived else "") for c in clients}
        if st.session_state.get("client_pick") not in labels:
            st.session_state.pop("client_pick", None)
        client_id = top[0].selectbox(
            "Client", list(labels), format_func=labels.get, key="client_pick"
        )
        client = next(c for c in clients if c.id == client_id)

        # ---- client details ---------------------------------------------------
        with st.expander(f"Details of {client.name}"):
            with st.form(f"edit_client_{client.id}", border=False):
                name = st.text_input("Company name", value=client.name)
                abbreviation = st.text_input("Abbreviation", value=client.abbreviation)
                address = st.text_area(
                    "Address lines (printed under the name in letters)",
                    value=client.address,
                )
                notes = st.text_area("Notes", value=client.notes)
                col1, col2 = st.columns(2)
                save = col1.form_submit_button("Save", type="primary")
                toggle = col2.form_submit_button(
                    "Restore" if client.archived else "Archive"
                )
            try:
                if save:
                    directory.update_client(
                        session, client, name, abbreviation, notes, address
                    )
                    session.commit()
                    flash("success", "Client saved.")
                    st.rerun()
                if toggle:
                    directory.set_archived(session, client, not client.archived)
                    session.commit()
                    flash("success", "Client updated.")
                    st.rerun()
            except ValueError as e:
                _fail(session, e)
            if confirm_delete(f"del_client_{client.id}", f"client {client.name}"):
                try:
                    directory.delete_client(session, client)
                    session.commit()
                    flash("success", "Client deleted.")
                    st.rerun()
                except ValueError as e:
                    _fail(session, e)

        # ---- contacts -----------------------------------------------------------
        head = st.columns([6, 2], vertical_alignment="bottom")
        head[0].subheader("Contacts")
        if head[1].button("Add contact", icon=":material/add:", key="add_contact"):
            _new_contact_dialog(client.id)
        contacts = directory.list_contacts(
            session, client, include_archived=show_archived
        )
        if contacts:
            event = st.dataframe(
                [
                    {
                        "Name": c.name,
                        "Email": c.email,
                        "Role": c.role,
                        "Language": LANGUAGE_NAMES.get(c.language, c.language),
                        "Archived": c.archived,
                    }
                    for c in contacts
                ],
                hide_index=True,
                use_container_width=True,
                on_select="rerun",
                selection_mode="single-row",
                key=f"contacts_{client.id}",
            )
            contact: Contact | None = _picked(event, contacts)
            if contact is None:
                st.caption("Select a row to edit, archive or delete it.")
            else:
                with st.form(f"edit_contact_{contact.id}"):
                    e_name = st.text_input("Name", value=contact.name)
                    e_email = st.text_input("Email", value=contact.email)
                    e_role = st.text_input("Role", value=contact.role)
                    e_lang = st.selectbox(
                        "Preferred language",
                        LANGUAGES,
                        index=LANGUAGES.index(contact.language)
                        if contact.language in LANGUAGES
                        else 0,
                        format_func=LANGUAGE_NAMES.get,
                    )
                    col1, col2 = st.columns(2)
                    save_c = col1.form_submit_button("Save contact", type="primary")
                    toggle_c = col2.form_submit_button(
                        "Restore" if contact.archived else "Archive"
                    )
                try:
                    if save_c:
                        directory.update_contact(
                            session, contact, e_name, e_email, e_role, e_lang
                        )
                        session.commit()
                        flash("success", "Contact saved.")
                        st.rerun()
                    if toggle_c:
                        directory.set_archived(session, contact, not contact.archived)
                        session.commit()
                        flash("success", "Contact updated.")
                        st.rerun()
                except ValueError as e:
                    _fail(session, e)
                if confirm_delete(f"del_contact_{contact.id}", f"{contact.name}"):
                    directory.delete_contact(session, contact)
                    session.commit()
                    flash("success", "Contact deleted.")
                    st.rerun()
        else:
            st.caption("No contacts yet.")

        # ---- projects -----------------------------------------------------------
        head = st.columns([6, 2], vertical_alignment="bottom")
        head[0].subheader("Projects")
        if head[1].button("Add project", icon=":material/add:", key="add_project"):
            _new_project_dialog(client.id)
        definitions = custom_fields.list_definitions(session, "project")
        projects = directory.list_projects(
            session, client, include_archived=show_archived
        )
        if projects:
            event = st.dataframe(
                [
                    {
                        "Name": p.name,
                        "Code": p.code,
                        "Status": p.status,
                        "Archived": p.archived,
                        **{
                            d.label: p.custom_values.get(d.key, "") for d in definitions
                        },
                    }
                    for p in projects
                ],
                hide_index=True,
                use_container_width=True,
                on_select="rerun",
                selection_mode="single-row",
                key=f"projects_{client.id}",
            )
            project: Project | None = _picked(event, projects)
            if project is None:
                st.caption("Select a row to edit, archive or delete it.")
            else:
                with st.form(f"edit_project_{project.id}"):
                    e_name = st.text_input("Project name", value=project.name)
                    e_code = st.text_input("Project code", value=project.code)
                    e_status = st.selectbox(
                        "Status",
                        directory.PROJECT_STATUSES,
                        index=directory.PROJECT_STATUSES.index(project.status),
                    )
                    e_notes = st.text_area("Notes", value=project.notes)
                    e_raw = {
                        d.key: render_custom_field(
                            d,
                            current=project.custom_values.get(d.key, ""),
                            key=f"edit_{project.id}",
                        )
                        for d in definitions
                    }
                    col1, col2 = st.columns(2)
                    save_p = col1.form_submit_button("Save project", type="primary")
                    toggle_p = col2.form_submit_button(
                        "Restore" if project.archived else "Archive"
                    )
                try:
                    if save_p:
                        values = custom_fields.normalize_values(definitions, e_raw)
                        directory.update_project(
                            session, project, e_name, e_code, e_notes, e_status, values
                        )
                        session.commit()
                        flash("success", "Project saved.")
                        st.rerun()
                    if toggle_p:
                        directory.set_archived(session, project, not project.archived)
                        session.commit()
                        flash("success", "Project updated.")
                        st.rerun()
                except ValueError as e:
                    _fail(session, e)
                if confirm_delete(
                    f"del_project_{project.id}", f"project {project.name}"
                ):
                    try:
                        directory.delete_project(session, project)
                        session.commit()
                        flash("success", "Project deleted.")
                        st.rerun()
                    except ValueError as e:
                        _fail(session, e)
        else:
            st.caption("No projects for this client yet.")

    # ---- import / export ----------------------------------------------------------
    st.divider()
    with st.expander("Import / export (Excel)"):
        st.caption(
            "Export gives one workbook with Clients, Contacts and Projects sheets. "
            "Edit it in Excel and import it back: rows are matched by name (or email "
            "for contacts), new ones are added and existing ones updated. Nothing is "
            "deleted, and nothing is imported unless every row is valid."
        )
        st.download_button(
            "Export all to Excel",
            transfer.export_workbook(session),
            file_name="secretary-directory.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            icon=":material/download:",
        )
        upload = st.file_uploader(
            "Import an Excel file", type=["xlsx"], key="import_xlsx"
        )
        if upload is not None and st.button("Import", type="primary"):
            report = transfer.import_workbook(session, upload.getvalue())
            if report.ok:
                session.commit()
                flash("success", f"Imported - {report.summary()}.")
                st.rerun()
            else:
                session.rollback()
                st.error("Nothing was imported. Fix these rows and try again:")
                st.markdown("\n".join(f"- {e}" for e in report.errors[:50]))
