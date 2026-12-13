import streamlit as st

from secretary.db.models import Client, Contact, Project
from secretary.services import custom_fields, directory, transfer
from secretary.ui.common import (
    db,
    delete_selected,
    flash,
    render_custom_field,
    show_flash,
)

LANGUAGES = ["", "en", "ar"]
LANGUAGE_NAMES = {"": "(none)", "en": "English", "ar": "Arabic"}
_HINT = (
    "Click a row, or use the search box, to change its details. Tick several rows "
    "to delete them all at once."
)

st.title("Clients, projects and contacts")
st.caption(
    "Three separate lists. Each one can optionally be linked to the others "
    "(a project can have several clients, a contact several projects, ...)."
)
show_flash()


def _fail(session, error: Exception) -> None:
    session.rollback()
    st.error(str(error))


def _gen() -> int:
    """Changes after every successful save, so no widget keeps a selection or a
    list of links from before: Streamlit would otherwise show stale values
    and a later Save would silently undo the change."""
    return st.session_state.get("_gen", 0)


def _label(record) -> str:
    """Name for a picker; contacts show their email so namesakes can be told apart."""
    email = getattr(record, "email", "")
    return record.name + (f" <{email}>" if email else "")


def _chosen(event, records: list, kind: str, archived: bool) -> list:
    """The records to work on: the selected table rows, or else the one picked
    from the search box under the table. Empty when nothing is chosen."""
    rows = [records[i] for i in event.selection.rows if i < len(records)]
    if rows:
        return rows
    labels = {r.id: _label(r) for r in records}
    picked = st.selectbox(
        f"Or pick a {kind} to edit, archive or delete",
        list(labels),
        index=None,
        placeholder="Type to search...",
        format_func=labels.get,
        key=f"edit_pick_{kind}_{_gen()}_{archived}",
    )
    return [r for r in records if r.id == picked]


def _names(records) -> str:
    return ", ".join(r.name for r in records)


def _link_picker(label: str, options: list, current: list, key: str) -> list:
    """A multiselect over records; returns the chosen records."""
    labels = {r.id: _label(r) + (" (archived)" if r.archived else "") for r in options}
    ids = st.multiselect(
        label,
        list(labels),
        default=[r.id for r in current if r.id in labels],
        format_func=labels.get,
        key=f"{key}_{_gen()}",
    )
    return [r for r in options if r.id in ids]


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
    with db() as session:
        projects = _link_picker(
            "Projects (optional)",
            directory.list_projects(session),
            [],
            "new_client_projects",
        )
        contacts = _link_picker(
            "Contacts (optional)",
            directory.list_contacts(session),
            [],
            "new_client_contacts",
        )
        if st.button("Add client", type="primary"):
            try:
                created = directory.create_client(
                    session, name, abbreviation, notes, address
                )
                directory.set_links(created, projects=projects, contacts=contacts)
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
            flash("success", f"Client '{created.name}' added.")
            st.rerun()


@st.dialog("New project")
def _new_project_dialog() -> None:
    with db() as session:
        definitions = custom_fields.list_definitions(session, "project")
        name = st.text_input("Project name")
        code = st.text_input(
            "Project code",
            help="Used in the reference number: SRM/<code>/<number>. Letters, digits, - _ .",
        )
        notes = st.text_area("Notes")
        raw = {d.key: render_custom_field(d, key="new_project") for d in definitions}
        clients = _link_picker(
            "Clients (optional)", directory.list_clients(session), [], "new_project_cl"
        )
        contacts = _link_picker(
            "Contacts (optional)",
            directory.list_contacts(session),
            [],
            "new_project_co",
        )
        if st.button("Add project", type="primary"):
            try:
                values = custom_fields.normalize_values(definitions, raw)
                created = directory.create_project(
                    session, None, name, code, notes, values
                )
                directory.set_links(created, clients=clients, contacts=contacts)
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
            flash("success", f"Project '{created.name}' added.")
            st.rerun()


@st.dialog("New contact")
def _new_contact_dialog() -> None:
    name = st.text_input("Name")
    email = st.text_input("Email")
    role = st.text_input("Role (e.g. Project Engineer)")
    language = st.selectbox(
        "Preferred language", LANGUAGES, format_func=LANGUAGE_NAMES.get
    )
    with db() as session:
        clients = _link_picker(
            "Clients (optional)", directory.list_clients(session), [], "new_contact_cl"
        )
        projects = _link_picker(
            "Projects (optional)",
            directory.list_projects(session),
            [],
            "new_contact_pr",
        )
        if st.button("Add contact", type="primary"):
            try:
                created = directory.create_contact(
                    session, None, name, email, role, language
                )
                directory.set_links(created, clients=clients, projects=projects)
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
            flash("success", f"Contact '{created.name}' added.")
            st.rerun()


# ---- the three lists ----------------------------------------------------------


def _clients_tab(session, show_archived: bool) -> None:
    head = st.columns([6, 2], vertical_alignment="bottom")
    head[0].subheader("Clients")
    if head[1].button("New client", icon=":material/add:", key="add_client"):
        _new_client_dialog()
    clients = directory.list_clients(session, include_archived=show_archived)
    if not clients:
        st.info("No clients yet. Press **New client** or import an Excel file.")
        return
    event = st.dataframe(
        [
            {
                "Name": c.name,
                "Abbreviation": c.abbreviation,
                "Projects": _names(c.projects),
                "Contacts": _names(c.contacts),
                "Archived": c.archived,
            }
            for c in clients
        ],
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode="multi-row",
        key=f"clients_table_{_gen()}_{show_archived}",
    )
    picked = _chosen(event, clients, "client", show_archived)
    if not picked:
        st.caption(_HINT)
        return
    if len(picked) > 1:
        st.caption("Select a single row to edit its details.")
        delete_selected(
            session, picked, "client", directory.delete_client, key="del_clients"
        )
        return
    client: Client = picked[0]
    st.subheader(f"Edit {client.name}")
    with st.form(f"edit_client_{client.id}"):
        name = st.text_input("Company name", value=client.name)
        abbreviation = st.text_input("Abbreviation", value=client.abbreviation)
        address = st.text_area(
            "Address lines (printed under the name in letters)", value=client.address
        )
        notes = st.text_area("Notes", value=client.notes)
        projects = _link_picker(
            "Projects",
            directory.list_projects(session, include_archived=True),
            client.projects,
            f"cl_projects_{client.id}",
        )
        contacts = _link_picker(
            "Contacts",
            directory.list_contacts(session, include_archived=True),
            client.contacts,
            f"cl_contacts_{client.id}",
        )
        col1, col2 = st.columns(2)
        save = col1.form_submit_button("Save client", type="primary")
        toggle = col2.form_submit_button("Restore" if client.archived else "Archive")
    try:
        if save:
            directory.update_client(session, client, name, abbreviation, notes, address)
            directory.set_links(client, projects=projects, contacts=contacts)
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
    delete_selected(
        session, [client], "client", directory.delete_client, key="del_clients"
    )


def _move_projects_panel(session, projects: list[Project]) -> None:
    """Move or link the selected projects to other clients."""
    label = (
        f"Move or link the {len(projects)} selected projects to clients"
        if len(projects) > 1
        else "Move or link this project to other clients"
    )
    with st.expander(label, expanded=len(projects) > 1):
        st.write("**Projects:** " + _names(projects))
        modes = {
            "add": "Also serve these clients (keep the current ones)",
            "replace": "Move: serve only these clients",
            "remove": "Stop serving these clients",
        }
        mode = st.radio(
            "What to do",
            list(modes),
            format_func=modes.get,
            key=f"move_mode_{len(projects)}",
        )
        picked = _link_picker(
            "Clients",
            directory.list_clients(session, include_archived=True),
            [],
            f"move_clients_{'-'.join(str(p.id) for p in projects)}",
        )
        if st.button("Apply", type="primary", key="move_apply"):
            try:
                directory.link_projects_to_clients(projects, picked, mode)
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
            flash("success", f"Updated {len(projects)} project(s).")
            st.rerun()


def _projects_tab(session, show_archived: bool) -> None:
    head = st.columns([6, 2], vertical_alignment="bottom")
    head[0].subheader("Projects")
    if head[1].button("New project", icon=":material/add:", key="add_project"):
        _new_project_dialog()
    definitions = custom_fields.list_definitions(session, "project")
    projects = directory.list_projects(session, include_archived=show_archived)
    if not projects:
        st.caption("No projects yet.")
        return
    event = st.dataframe(
        [
            {
                "Name": p.name,
                "Code": p.code,
                "Status": p.status,
                "Clients": _names(p.clients),
                "Contacts": _names(p.contacts),
                "Archived": p.archived,
                **{d.label: p.custom_values.get(d.key, "") for d in definitions},
            }
            for p in projects
        ],
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode="multi-row",
        key=f"projects_table_{_gen()}_{show_archived}",
    )
    chosen = _chosen(event, projects, "project", show_archived)
    if not chosen:
        st.caption(_HINT + " Select several projects to move or link them to clients.")
        return
    _move_projects_panel(session, chosen)
    if len(chosen) > 1:
        st.caption("Select a single row to edit its details.")
        delete_selected(
            session, chosen, "project", directory.delete_project, key="del_projects"
        )
        return
    project: Project = chosen[0]
    st.subheader(f"Edit {project.name}")
    with st.form(f"edit_project_{project.id}"):
        name = st.text_input("Project name", value=project.name)
        code = st.text_input("Project code", value=project.code)
        status = st.selectbox(
            "Status",
            directory.PROJECT_STATUSES,
            index=directory.PROJECT_STATUSES.index(project.status),
        )
        notes = st.text_area("Notes", value=project.notes)
        raw = {
            d.key: render_custom_field(
                d,
                current=project.custom_values.get(d.key, ""),
                key=f"edit_{project.id}",
            )
            for d in definitions
        }
        clients = _link_picker(
            "Clients",
            directory.list_clients(session, include_archived=True),
            project.clients,
            f"pr_clients_{project.id}",
        )
        contacts = _link_picker(
            "Contacts",
            directory.list_contacts(session, include_archived=True),
            project.contacts,
            f"pr_contacts_{project.id}",
        )
        col1, col2 = st.columns(2)
        save = col1.form_submit_button("Save project", type="primary")
        toggle = col2.form_submit_button("Restore" if project.archived else "Archive")
    try:
        if save:
            values = custom_fields.normalize_values(definitions, raw)
            directory.update_project(
                session, project, name, code, notes, status, values
            )
            directory.set_links(project, clients=clients, contacts=contacts)
            session.commit()
            flash("success", "Project saved.")
            st.rerun()
        if toggle:
            directory.set_archived(session, project, not project.archived)
            session.commit()
            flash("success", "Project updated.")
            st.rerun()
    except ValueError as e:
        _fail(session, e)
    delete_selected(
        session, [project], "project", directory.delete_project, key="del_projects"
    )


def _contacts_tab(session, show_archived: bool) -> None:
    head = st.columns([6, 2], vertical_alignment="bottom")
    head[0].subheader("Contacts")
    if head[1].button("New contact", icon=":material/add:", key="add_contact"):
        _new_contact_dialog()
    contacts = directory.list_contacts(session, include_archived=show_archived)
    if not contacts:
        st.caption("No contacts yet.")
        return
    event = st.dataframe(
        [
            {
                "Name": c.name,
                "Email": c.email,
                "Role": c.role,
                "Language": LANGUAGE_NAMES.get(c.language, c.language),
                "Clients": _names(c.clients),
                "Projects": _names(c.projects),
                "Archived": c.archived,
            }
            for c in contacts
        ],
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode="multi-row",
        key=f"contacts_table_{_gen()}_{show_archived}",
    )
    picked = _chosen(event, contacts, "contact", show_archived)
    if not picked:
        st.caption(_HINT)
        return
    if len(picked) > 1:
        st.caption("Select a single row to edit its details.")
        delete_selected(
            session, picked, "contact", directory.delete_contact, key="del_contacts"
        )
        return
    contact: Contact = picked[0]
    st.subheader(f"Edit {contact.name}")
    with st.form(f"edit_contact_{contact.id}"):
        name = st.text_input("Name", value=contact.name)
        email = st.text_input("Email", value=contact.email)
        role = st.text_input("Role", value=contact.role)
        language = st.selectbox(
            "Preferred language",
            LANGUAGES,
            index=LANGUAGES.index(contact.language)
            if contact.language in LANGUAGES
            else 0,
            format_func=LANGUAGE_NAMES.get,
        )
        clients = _link_picker(
            "Clients",
            directory.list_clients(session, include_archived=True),
            contact.clients,
            f"co_clients_{contact.id}",
        )
        projects = _link_picker(
            "Projects",
            directory.list_projects(session, include_archived=True),
            contact.projects,
            f"co_projects_{contact.id}",
        )
        col1, col2 = st.columns(2)
        save = col1.form_submit_button("Save contact", type="primary")
        toggle = col2.form_submit_button("Restore" if contact.archived else "Archive")
    try:
        if save:
            directory.update_contact(session, contact, name, email, role, language)
            directory.set_links(contact, clients=clients, projects=projects)
            session.commit()
            flash("success", "Contact saved.")
            st.rerun()
        if toggle:
            directory.set_archived(session, contact, not contact.archived)
            session.commit()
            flash("success", "Contact updated.")
            st.rerun()
    except ValueError as e:
        _fail(session, e)
    delete_selected(
        session, [contact], "contact", directory.delete_contact, key="del_contacts"
    )


def _import_export_tab(session) -> None:
    st.caption(
        "Export gives one workbook with Clients, Contacts, Projects and Message "
        "types sheets. Edit it in Excel and import it back: rows are matched by "
        "name (or email for contacts), new ones are added and existing ones "
        "updated. Links are written as names separated by `;` and are only added, "
        "never removed. Nothing is deleted, and nothing is imported unless every "
        "row is valid."
    )
    if st.button("Prepare Excel file", icon=":material/table:"):
        st.session_state["export_xlsx"] = transfer.export_workbook(session)
    if st.session_state.get("export_xlsx"):
        st.download_button(
            "Download the Excel file",
            st.session_state["export_xlsx"],
            file_name="secretary-directory.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            icon=":material/download:",
        )
    upload = st.file_uploader("Import an Excel file", type=["xlsx"], key="import_xlsx")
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


with db() as session:
    show_archived = st.toggle("Show archived")
    # a key makes the page remember the open tab through reruns (without it,
    # every saved change or delete would jump back to the first tab), and only
    # the open tab is built
    tab_clients, tab_projects, tab_contacts, tab_excel = st.tabs(
        ["Clients", "Projects", "Contacts", "Import / export (Excel)"],
        key="clients_page_tab",
        on_change="rerun",
    )
    with tab_clients:
        if tab_clients.open:
            _clients_tab(session, show_archived)
    with tab_projects:
        if tab_projects.open:
            _projects_tab(session, show_archived)
    with tab_contacts:
        if tab_contacts.open:
            _contacts_tab(session, show_archived)
    with tab_excel:
        if tab_excel.open:
            _import_export_tab(session)
