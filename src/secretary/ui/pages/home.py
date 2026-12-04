import streamlit as st

import secretary
from secretary.services.directory import list_clients
from secretary.ui.common import db

st.title("Secretary")
st.caption(f"Version {secretary.__version__}")

with db() as session:
    clients = list_clients(session)
    n_clients = len(clients)
    n_projects = sum(1 for c in clients for p in c.projects if not p.archived)

col1, col2 = st.columns(2)
col1.metric("Clients", n_clients)
col2.metric("Active projects", n_projects)

if n_clients == 0:
    st.info("Start by adding a client under **Clients and contacts**.")
st.caption("Sending emails arrives in a later milestone (see docs/PRD.md).")
