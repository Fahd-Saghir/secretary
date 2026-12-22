import datetime as dt
from decimal import Decimal

import streamlit as st

from secretary.services import directory, invoices, sending, timeline
from secretary.services import message_types as mts
from secretary.ui.common import db, show_document_details

st.title("Timeline")
st.caption(
    "Everything sent, or only what went to one client or project. Click a column heading to "
    "sort; use the filters to narrow it down."
)
today = dt.date.today()

with db() as session:
    clients = directory.list_clients(session, include_archived=True)
    names = {0: "All clients", **{c.id: c.name for c in clients}}
    col1, col2 = st.columns(2)
    client_id = col1.selectbox("Client", list(names), format_func=names.get)
    projects = directory.list_projects(session, include_archived=True)
    project_names = {0: "All projects", **{p.id: p.name for p in projects}}
    project_id = col2.selectbox(
        "Project", list(project_names), format_func=project_names.get
    )
    if project_id:
        project = next(p for p in projects if p.id == project_id)
        st.markdown(
            " &nbsp;|&nbsp; ".join(
                f"**{label}:** {value}"
                for label, value in timeline.project_header(session, project)
            )
        )

    types = {
        0: "All types",
        **{t.id: t.name for t in mts.list_message_types(session, True)},
    }
    col3, col4, col5 = st.columns(3)
    type_id = col3.selectbox("Message type", list(types), format_func=types.get)
    status = col4.selectbox(
        "Status",
        [""] + list(sending.STATUS_LABELS),
        format_func=lambda s: sending.STATUS_LABELS.get(s, "All"),
    )
    period = col5.date_input("Dates", value=(), format="DD/MM/YYYY")
    date_from = period[0] if len(period) > 0 else None
    date_to = period[1] if len(period) > 1 else date_from

    rows = timeline.list_documents(
        session,
        client_id or None,
        project_id or None,
        type_id or None,
        status,
        date_from,
        date_to,
        limit=501,
    )
    if not rows:
        st.info("Nothing sent here yet.")
        st.stop()
    if len(rows) > 500:
        rows = rows[:500]
        st.caption("Showing the latest 500; narrow the filters to see more.")

    def invoice_text(invoice):
        if invoice is None:
            return ""
        state = invoices.STATUSES[invoices.status(invoice, today)]
        return f"{Decimal(invoice.amount):,.2f} ({state})"

    st.dataframe(
        [
            {
                "Date": doc.doc_date,
                "Ref": doc.ref,
                "Type": doc.message_type.name,
                "Project": doc.project.name,
                "Authority": doc.authority.name if doc.authority else "",
                "Contacts": ", ".join(map(directory.contact_label, doc.contacts)),
                "To": ", ".join(doc.to_addresses),
                "Status": sending.STATUS_LABELS.get(doc.status, doc.status),
                "Invoice": invoice_text(invoice),
            }
            for doc, invoice in rows
        ],
        hide_index=True,
        use_container_width=True,
    )

    labels = {
        doc.id: f"{doc.doc_date:%d/%m/%Y} - {doc.ref} - {doc.subject}"
        for doc, _ in rows
    }
    chosen = st.selectbox("Open", list(labels), format_func=labels.get)
    show_document_details(next(doc for doc, _ in rows if doc.id == chosen))
