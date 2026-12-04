import streamlit as st

from secretary.services import custom_fields
from secretary.ui.common import db, flash, show_flash

TYPE_LABELS = {
    "text": "Short text",
    "long_text": "Long text",
    "number": "Number",
    "date": "Date",
    "dropdown": "Dropdown",
}

st.title("Project fields")
st.caption(
    "Extra fields for every project (e.g. site, PO number, contract value). "
    "The key is the placeholder name usable in templates, as project.<key>."
)
show_flash()

with db() as session:
    definitions = custom_fields.list_definitions(session, "project")
    for i, d in enumerate(definitions):
        cols = st.columns([4, 2, 1, 1, 1])
        cols[0].markdown(f"**{d.label}**  \n`{d.key}`")
        cols[1].write(TYPE_LABELS[d.field_type] + (" - required" if d.required else ""))
        if cols[2].button("Up", key=f"up_{d.id}", disabled=i == 0):
            custom_fields.move_definition(session, d, -1)
            session.commit()
            st.rerun()
        if cols[3].button(
            "Down", key=f"down_{d.id}", disabled=i == len(definitions) - 1
        ):
            custom_fields.move_definition(session, d, 1)
            session.commit()
            st.rerun()
        if cols[4].button("Delete", key=f"del_{d.id}"):
            st.session_state["confirm_delete"] = d.id
            st.rerun()
        if st.session_state.get("confirm_delete") == d.id:
            st.warning(
                f"Delete '{d.label}'? Its values are removed from every project "
                "and this cannot be undone."
            )
            yes, no = st.columns(2)
            if yes.button("Yes, delete", key=f"yes_{d.id}"):
                custom_fields.delete_definition(session, d)
                session.commit()
                st.session_state.pop("confirm_delete")
                flash("success", f"Field '{d.label}' deleted.")
                st.rerun()
            if no.button("Cancel", key=f"no_{d.id}"):
                st.session_state.pop("confirm_delete")
                st.rerun()
    if not definitions:
        st.info("No custom fields yet.")

    st.subheader("Add a field")
    with st.form("add_field", clear_on_submit=True):
        label = st.text_input("Label", help="Shown in forms, e.g. PO Number")
        field_type = st.selectbox(
            "Type", list(TYPE_LABELS), format_func=TYPE_LABELS.get
        )
        options = st.text_area("Dropdown options (one per line)")
        default = st.text_input("Default value")
        required = st.checkbox("Required")
        if st.form_submit_button("Add field"):
            try:
                custom_fields.create_definition(
                    session,
                    "project",
                    label,
                    field_type,
                    required=required,
                    default=default,
                    options=options.splitlines(),
                )
                session.commit()
                flash("success", f"Field '{label.strip()}' added.")
                st.rerun()
            except ValueError as e:
                session.rollback()
                st.error(str(e))
