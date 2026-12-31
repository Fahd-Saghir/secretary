import streamlit as st

from secretary.services import sending
from secretary.services.times import uae_time
from secretary.ui.common import db, show_document_details, show_flash

st.title("Send log")
show_flash()
st.caption("Every letter created and every email sent, newest first (the latest 200).")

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
                "When": uae_time(d.created_at).strftime("%Y-%m-%d %H:%M"),
                "Ref": d.ref,
                "Type": d.message_type.name,
                "Client": d.client_name,
                "Project": d.project.name,
                "Recipient": d.recipient.name if d.recipient else "",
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
    show_document_details(session, next(d for d in documents if d.id == chosen))
