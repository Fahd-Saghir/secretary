import datetime as dt
from decimal import Decimal

import streamlit as st

from secretary.services import directory, invoices, sending
from secretary.ui.common import db, flash, show_flash

TABLE_LIMIT = 500


def money(value) -> str:
    return f"{Decimal(value):,.2f}"


st.title("Invoices")
st.caption(
    "Created automatically when an invoice-type message is sent. "
    "Outstanding means not yet paid; overdue means past its due date."
)
show_flash()
today = dt.date.today()

with db() as session:
    clients = directory.list_clients(session, include_archived=True)
    col1, col2, col3 = st.columns(3)
    client_names = {0: "All clients", **{c.id: c.name for c in clients}}
    client_id = col1.selectbox(
        "Client", list(client_names), format_func=client_names.get
    )
    project_names = {0: "All projects"}
    if client_id:
        client = next(c for c in clients if c.id == client_id)
        project_names.update(
            {
                p.id: p.name
                for p in directory.list_projects(session, client, include_archived=True)
            }
        )
    project_id = col2.selectbox(
        "Project",
        list(project_names),
        format_func=project_names.get,
        key=f"inv_project_{client_id}",
    )
    state = col3.selectbox(
        "Status",
        [""] + list(invoices.STATUSES),
        format_func=lambda s: invoices.STATUSES.get(s, "All"),
    )

    scope = {"client_id": client_id or None, "project_id": project_id or None}
    # totals are over everything unpaid in scope, whatever the table shows
    totals = invoices.totals(
        invoices.list_invoices(session, today, state="unpaid", limit=None, **scope),
        today,
    )
    m1, m2 = st.columns(2)
    m1.metric(
        "Outstanding",
        money(totals["outstanding"]),
        f"{totals['outstanding_count']} invoices",
        delta_color="off",
    )
    m2.metric(
        "Overdue",
        money(totals["overdue"]),
        f"{totals['overdue_count']} invoices",
        delta_color="off",
    )

    rows = invoices.list_invoices(
        session, today, state=state, limit=TABLE_LIMIT + 1, **scope
    )
    if not rows:
        st.info("No invoices here yet.")
        st.stop()
    if len(rows) > TABLE_LIMIT:
        rows = rows[:TABLE_LIMIT]
        st.caption(f"Showing the first {TABLE_LIMIT}; narrow the filters to see more.")
    st.dataframe(
        [
            {
                "Ref": i.document.ref,
                "Client": i.document.client.name,
                "Project": i.document.project.name,
                "Issued": i.document.doc_date,
                "Due": i.due_date,
                "Amount": money(i.amount),
                "Status": invoices.STATUSES[invoices.status(i, today)],
                "Delivery": ""
                if i.document.status == "sent"
                else sending.STATUS_LABELS[i.document.status],
                "Paid": i.paid_date,
            }
            for i in rows
        ],
        hide_index=True,
        use_container_width=True,
    )

    st.subheader("Payment")
    labels = {
        i.id: f"{i.document.ref} - {i.document.client.name} - {money(i.amount)}"
        for i in rows
    }
    chosen = st.selectbox("Invoice", list(labels), format_func=labels.get)
    invoice = next(i for i in rows if i.id == chosen)
    if invoice.paid_date:
        st.write(f"Paid on {invoice.paid_date:%d/%m/%Y}.")
        if st.button("Mark as unpaid"):
            invoices.mark_unpaid(session, invoice)
            session.commit()
            flash("success", f"{invoice.document.ref} is unpaid again.")
            st.rerun()
    else:
        paid_on = st.date_input("Paid on", value=today, format="DD/MM/YYYY")
        if st.button("Mark as paid"):
            try:
                invoices.mark_paid(session, invoice, paid_on, today)
                session.commit()
                flash("success", f"{invoice.document.ref} marked as paid.")
                st.rerun()
            except ValueError as e:
                session.rollback()
                st.error(str(e))
