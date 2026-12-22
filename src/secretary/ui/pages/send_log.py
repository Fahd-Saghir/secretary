import streamlit as st

from secretary.services import sending
from secretary.services.directory import contact_label
from secretary.ui.common import db, show_document_details

st.title("Send log")
st.caption("Every send attempt, newest first (the latest 200).")

status = st.selectbox(
    "Show",
    [""] + list(sending.STATUS_LABELS),
    format_func=lambda s: sending.STATUS_LABELS.get(s, "All"),
)

with db() as session:
    documents = sending.recent_documents(session, status)
    if not documents:
        st.info("Nothing here yet.")
        st.stop()
    st.dataframe(
        [
            {
                "When": d.created_at.strftime("%Y-%m-%d %H:%M"),
                "Ref": d.ref,
                "Type": d.message_type.name,
                "Client": d.client.name if d.client else "",
                "Project": d.project.name,
                "Authority": d.authority.name if d.authority else "",
                "Contacts": ", ".join(map(contact_label, d.contacts)),
                "To": ", ".join(d.to_addresses),
                "Subject": d.subject,
                "Status": sending.STATUS_LABELS.get(d.status, d.status),
            }
            for d in documents
        ],
        hide_index=True,
        use_container_width=True,
    )

    labels = {d.id: f"{d.ref} - {d.subject or d.message_type.name}" for d in documents}
    chosen = st.selectbox("Details", list(labels), format_func=labels.get)
    show_document_details(next(d for d in documents if d.id == chosen))
