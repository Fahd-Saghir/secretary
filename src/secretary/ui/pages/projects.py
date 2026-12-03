import streamlit as st

from secretary.services import custom_fields, directory
from secretary.ui.common import db, flash, render_custom_field, show_flash

st.title("Projects")
show_flash()

with db() as session:
    clients = directory.list_clients(session)
    if not clients:
        st.info("Add a client first under **Clients and contacts**.")
        st.stop()

    labels = {c.id: c.name for c in clients}
    client_id = st.selectbox("Client", list(labels), format_func=labels.get)
    client = next(c for c in clients if c.id == client_id)
    definitions = custom_fields.list_definitions(session, "project")
    show_archived = st.checkbox("Show archived")

    projects = directory.list_projects(session, client, include_archived=show_archived)
    if projects:
        st.dataframe(
            [
                {
                    "Name": p.name,
                    "Code": p.code,
                    "Status": p.status,
                    "Archived": p.archived,
                    **{d.label: p.custom_values.get(d.key, "") for d in definitions},
                }
                for p in projects
            ],
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.caption("No projects for this client yet.")

    # ---- add project --------------------------------------------------------
    with st.expander("Add a project", expanded=not projects):  # noqa: SIM117
        with st.form(f"add_project_{client.id}", clear_on_submit=True):
            name = st.text_input("Project name")
            code = st.text_input("Project code")
            notes = st.text_area("Notes")
            raw = {
                d.key: render_custom_field(d, key=f"new_{client.id}")
                for d in definitions
            }
            if st.form_submit_button("Add project"):
                try:
                    values = custom_fields.normalize_values(definitions, raw)
                    directory.create_project(session, client, name, code, notes, values)
                    session.commit()
                    flash("success", f"Project '{name.strip()}' added.")
                    st.rerun()
                except ValueError as e:
                    session.rollback()
                    st.error(str(e))

    # ---- edit project -------------------------------------------------------
    if projects:
        with st.expander("Edit or archive a project"):
            plabels = {p.id: p.name for p in projects}
            project_id = st.selectbox(
                "Project", list(plabels), format_func=plabels.get, key="project_pick"
            )
            project = next(p for p in projects if p.id == project_id)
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
                save = col1.form_submit_button("Save project")
                toggle = col2.form_submit_button(
                    "Restore project" if project.archived else "Archive project"
                )
            try:
                if save:
                    values = custom_fields.normalize_values(definitions, e_raw)
                    directory.update_project(
                        session, project, e_name, e_code, e_notes, e_status, values
                    )
                    session.commit()
                    flash("success", "Project saved.")
                    st.rerun()
                if toggle:
                    directory.set_archived(session, project, not project.archived)
                    session.commit()
                    flash("success", "Project updated.")
                    st.rerun()
            except ValueError as e:
                session.rollback()
                st.error(str(e))
