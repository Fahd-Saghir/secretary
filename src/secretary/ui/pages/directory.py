import streamlit as st

from secretary.db.models import Project, Recipient
from secretary.services import custom_fields, directory, transfer
from secretary.ui.common import (
    db,
    delete_selected,
    flash,
    render_custom_field,
    show_flash,
)

_HINT = (
    "Click a row, or use the search box, to change its details. Tick several rows "
    "to delete them all at once."
)

st.title("Projects and recipients")
st.caption(
    "Two separate lists. A project can optionally be linked to recipients, and "
    "a recipient to projects. A recipient is who a letter is addressed to: a "
    "name and an address."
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


def _chosen(event, records: list, kind: str, archived: bool) -> list:
    """The records to work on: the selected table rows, or else the one picked
    from the search box under the table. Empty when nothing is chosen."""
    rows = [records[i] for i in event.selection.rows if i < len(records)]
    if rows:
        return rows
    labels = {r.id: r.name for r in records}
    picked = st.selectbox(
        "Or pick one to edit, archive or delete",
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
    labels = {r.id: r.name + (" (archived)" if r.archived else "") for r in options}
    ids = st.multiselect(
        label,
        list(labels),
        default=[r.id for r in current if r.id in labels],
        format_func=labels.get,
        key=f"{key}_{_gen()}",
    )
    return [r for r in options if r.id in ids]


# ---- dialogs: adding things ---------------------------------------------------


def _detail_inputs(key: str, project: Project | None = None) -> dict[str, str]:
    """The Client box and a name and email box per engineer; the typed values by column.

    No max_chars: a box would cut the text silently, and too long text is an error."""

    def box(column: str, **options) -> str:
        return st.text_input(
            directory.PROJECT_DETAILS[column],
            value=getattr(project, column) if project else "",
            key=f"detail_{key}_{column}_{_gen()}",
            **options,
        )

    values = {
        "client_name": box(
            "client_name",
            help="Plain text, printed in letters as {{ project.client }}.",
        )
    }
    for n in directory.ENGINEERS:
        name_box, email_box = st.columns(2)
        with name_box:
            values[f"engineer{n}_name"] = box(f"engineer{n}_name")
        with email_box:
            values[f"engineer{n}_email"] = box(f"engineer{n}_email")
    return values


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
        details = _detail_inputs("new")
        raw = {d.key: render_custom_field(d, key="new_project") for d in definitions}
        recipients = _link_picker(
            "Recipients (optional)",
            directory.list_recipients(session),
            [],
            "new_project_rc",
        )
        if st.button("Add project", type="primary"):
            try:
                values = custom_fields.normalize_values(definitions, raw)
                created = directory.create_project(
                    session, name, code, notes, values, details
                )
                directory.set_links(created, recipients=recipients)
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
            flash("success", f"Project '{created.name}' added.")
            st.rerun()


@st.dialog("New recipient")
def _new_recipient_dialog() -> None:
    name = st.text_input("Recipient name")
    address = st.text_area(
        "Address lines (printed under the name in letters)",
        help="e.g. PO box, city, country - one per line",
    )
    with db() as session:
        projects = _link_picker(
            "Projects (optional)",
            directory.list_projects(session),
            [],
            "new_recipient_pr",
        )
        if st.button("Add recipient", type="primary"):
            try:
                created = directory.create_recipient(session, name, address)
                directory.set_links(created, projects=projects)
                session.commit()
            except ValueError as e:
                _fail(session, e)
                return
            flash("success", f"Recipient '{created.name}' added.")
            st.rerun()


# ---- the lists ----------------------------------------------------------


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
                "Client": p.client_name,
                "Recipients": _names(p.recipients),
                "Archived": p.archived,
                **{
                    transfer.field_header(d): p.custom_values.get(d.key, "")
                    for d in definitions
                },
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
        st.caption(_HINT)
        return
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
        details = _detail_inputs(str(project.id), project)
        raw = {
            d.key: render_custom_field(
                d,
                current=project.custom_values.get(d.key, ""),
                key=f"edit_{project.id}",
            )
            for d in definitions
        }
        recipients = _link_picker(
            "Recipients",
            directory.list_recipients(session, include_archived=True),
            project.recipients,
            f"pr_recipients_{project.id}",
        )
        col1, col2 = st.columns(2)
        save = col1.form_submit_button("Save project", type="primary")
        toggle = col2.form_submit_button("Restore" if project.archived else "Archive")
    try:
        if save:
            values = custom_fields.normalize_values(definitions, raw)
            directory.update_project(
                session, project, name, code, notes, status, values, details
            )
            directory.set_links(project, recipients=recipients)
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


def _recipients_tab(session, show_archived: bool) -> None:
    head = st.columns([6, 2], vertical_alignment="bottom")
    head[0].subheader("Recipients")
    if head[1].button("New recipient", icon=":material/add:", key="add_recipient"):
        _new_recipient_dialog()
    recipients = directory.list_recipients(session, include_archived=show_archived)
    if not recipients:
        st.info("No recipients yet. Press **New recipient** or import an Excel file.")
        return
    event = st.dataframe(
        [
            {
                "Name": r.name,
                "Address": r.address,
                "Projects": _names(r.projects),
                "Archived": r.archived,
            }
            for r in recipients
        ],
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode="multi-row",
        key=f"recipients_table_{_gen()}_{show_archived}",
    )
    picked = _chosen(event, recipients, "recipient", show_archived)
    if not picked:
        st.caption(_HINT)
        return
    if len(picked) > 1:
        st.caption("Select a single row to edit its details.")
        delete_selected(
            session,
            picked,
            "recipient",
            directory.delete_recipient,
            key="del_recipients",
        )
        return
    recipient: Recipient = picked[0]
    st.subheader(f"Edit {recipient.name}")
    with st.form(f"edit_recipient_{recipient.id}"):
        name = st.text_input("Recipient name", value=recipient.name)
        address = st.text_area(
            "Address lines (printed under the name in letters)", value=recipient.address
        )
        projects = _link_picker(
            "Projects",
            directory.list_projects(session, include_archived=True),
            recipient.projects,
            f"rc_projects_{recipient.id}",
        )
        col1, col2 = st.columns(2)
        save = col1.form_submit_button("Save recipient", type="primary")
        toggle = col2.form_submit_button("Restore" if recipient.archived else "Archive")
    try:
        if save:
            directory.update_recipient(session, recipient, name, address)
            directory.set_links(recipient, projects=projects)
            session.commit()
            flash("success", "Recipient saved.")
            st.rerun()
        if toggle:
            directory.set_archived(session, recipient, not recipient.archived)
            session.commit()
            flash("success", "Recipient updated.")
            st.rerun()
    except ValueError as e:
        _fail(session, e)
    delete_selected(
        session,
        [recipient],
        "recipient",
        directory.delete_recipient,
        key="del_recipients",
    )


def _import_export_tab(session) -> None:
    st.caption(
        "Export gives one workbook with Projects, Recipients and Message types "
        "sheets. Edit it in Excel and import it back: rows are matched by name, "
        "new ones are added and existing ones updated. Links are written as names "
        "separated by `;` and are only added, never removed. Nothing is deleted, "
        "and nothing is imported unless every row is valid. Workbooks from older "
        "versions still import; the old sheets that are no longer kept are ignored."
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
            _flash_import(report)
            st.rerun()
        else:
            session.rollback()
            st.error("Nothing was imported. Fix these rows and try again:")
            st.markdown("\n".join(f"- {e}" for e in report.errors[:50]))


def _flash_import(report: transfer.ImportReport) -> None:
    flash("success", " ".join([f"Imported - {report.summary()}.", *report.notes]))


with db() as session:
    show_archived = st.toggle("Show archived")
    # a key makes the page remember the open tab through reruns (without it,
    # every saved change or delete would jump back to the first tab), and only
    # the open tab is built
    tab_projects, tab_recipients, tab_excel = st.tabs(
        ["Projects", "Recipients", "Import / export (Excel)"],
        key="directory_page_tab",
        on_change="rerun",
    )
    with tab_projects:
        if tab_projects.open:
            _projects_tab(session, show_archived)
    with tab_recipients:
        if tab_recipients.open:
            _recipients_tab(session, show_archived)
    with tab_excel:
        if tab_excel.open:
            _import_export_tab(session)
