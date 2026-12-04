import streamlit as st

from secretary.services import directory
from secretary.ui.common import db, flash, show_flash

LANGUAGES = ["", "en", "ar"]

st.title("Clients and contacts")
show_flash()

# ---- add client -------------------------------------------------------------
with st.expander("Add a client"), st.form("add_client", clear_on_submit=True):
    name = st.text_input("Company name")
    abbreviation = st.text_input(
        "Abbreviation", help="Optional short code for the client, e.g. ACME"
    )
    address = st.text_area(
        "Address lines (printed under the name in letters)",
        help="e.g. city, country, department - one per line",
    )
    notes = st.text_area("Notes")
    if st.form_submit_button("Add client"):
        try:
            with db() as session:
                directory.create_client(session, name, abbreviation, notes, address)
            flash("success", f"Client '{name.strip()}' added.")
            st.rerun()
        except ValueError as e:
            st.error(str(e))

show_archived = st.checkbox("Show archived")

with db() as session:
    clients = directory.list_clients(session, include_archived=show_archived)
    if not clients:
        st.info("No clients yet.")
        st.stop()

    labels = {c.id: c.name + (" (archived)" if c.archived else "") for c in clients}
    client_id = st.selectbox(
        "Client", list(labels), format_func=labels.get, key="client_pick"
    )
    client = next(c for c in clients if c.id == client_id)

    # ---- edit client --------------------------------------------------------
    st.subheader(client.name)
    with st.form(f"edit_client_{client.id}"):
        name = st.text_input("Company name", value=client.name)
        abbreviation = st.text_input("Abbreviation", value=client.abbreviation)
        address = st.text_area(
            "Address lines (printed under the name in letters)", value=client.address
        )
        notes = st.text_area("Notes", value=client.notes)
        col1, col2 = st.columns(2)
        save = col1.form_submit_button("Save client")
        toggle = col2.form_submit_button(
            "Restore client" if client.archived else "Archive client"
        )
    try:
        if save:
            directory.update_client(session, client, name, abbreviation, notes, address)
            session.commit()
            flash("success", "Client saved.")
            st.rerun()
        if toggle:
            directory.set_archived(session, client, not client.archived)
            session.commit()
            flash("success", "Client updated.")
            st.rerun()
    except ValueError as e:
        session.rollback()
        st.error(str(e))

    # ---- contacts -----------------------------------------------------------
    st.subheader("Contacts")
    contacts = directory.list_contacts(session, client, include_archived=show_archived)
    if contacts:
        st.dataframe(
            [
                {
                    "Name": c.name,
                    "Email": c.email,
                    "Role": c.role,
                    "Language": c.language,
                    "Archived": c.archived,
                }
                for c in contacts
            ],
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.caption("No contacts yet.")

    with st.expander("Add a contact"):  # noqa: SIM117
        with st.form(f"add_contact_{client.id}", clear_on_submit=True):
            c_name = st.text_input("Name")
            c_email = st.text_input("Email")
            c_role = st.text_input("Role (e.g. Project Engineer)")
            c_lang = st.selectbox(
                "Preferred language", LANGUAGES, format_func=lambda x: x or "(none)"
            )
            if st.form_submit_button("Add contact"):
                try:
                    directory.create_contact(
                        session, client, c_name, c_email, c_role, c_lang
                    )
                    session.commit()
                    flash("success", f"Contact '{c_name.strip()}' added.")
                    st.rerun()
                except ValueError as e:
                    session.rollback()
                    st.error(str(e))

    if contacts:
        with st.expander("Edit or archive a contact"):
            clabels = {c.id: f"{c.name} <{c.email}>" for c in contacts}
            contact_id = st.selectbox(
                "Contact", list(clabels), format_func=clabels.get, key="contact_pick"
            )
            contact = next(c for c in contacts if c.id == contact_id)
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
                    format_func=lambda x: x or "(none)",
                )
                col1, col2 = st.columns(2)
                save_c = col1.form_submit_button("Save contact")
                toggle_c = col2.form_submit_button(
                    "Restore contact" if contact.archived else "Archive contact"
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
                session.rollback()
                st.error(str(e))
