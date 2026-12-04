import streamlit as st

from secretary.services import archive, sending
from secretary.ui.common import db

STATUS_LABELS = {
    "sent": "Sent",
    "partial": "Partly sent",
    "uncertain": "Unknown (check BCC)",
    "failed": "Failed",
    "pending": "Interrupted",
}

st.title("Send log")
st.caption("Every send attempt, newest first (the latest 200).")

status = st.selectbox(
    "Show",
    [""] + list(STATUS_LABELS),
    format_func=lambda s: STATUS_LABELS.get(s, "All"),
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
                "Client": d.client.name,
                "Project": d.project.name,
                "To": ", ".join(d.to_addresses),
                "Subject": d.subject,
                "Status": STATUS_LABELS.get(d.status, d.status),
            }
            for d in documents
        ],
        hide_index=True,
        use_container_width=True,
    )

    labels = {d.id: f"{d.ref} - {d.subject or d.message_type.name}" for d in documents}
    chosen = st.selectbox("Details", list(labels), format_func=labels.get)
    doc = next(d for d in documents if d.id == chosen)
    st.write(f"**Status:** {STATUS_LABELS.get(doc.status, doc.status)}")
    if doc.status == "pending":
        st.warning(
            "This send was interrupted (the program stopped while sending). "
            "Check with the recipient before sending again."
        )
    if doc.error:
        st.error(doc.error)
    st.write(f"**To:** {', '.join(doc.to_addresses)}")
    if doc.cc_addresses:
        st.write(f"**CC:** {', '.join(doc.cc_addresses)}")
    st.write(f"**BCC:** {doc.bcc_address or '(none)'}")
    st.text(doc.body)
    for label, relative, mime in (
        ("Download PDF", doc.pdf_file, "application/pdf"),
        ("Download Word file", doc.docx_file, "application/octet-stream"),
    ):
        path = archive.absolute(relative)
        if path.exists():
            st.download_button(
                label, path.read_bytes(), path.name, mime, key=f"{label}_{doc.id}"
            )
