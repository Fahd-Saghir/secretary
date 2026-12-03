import streamlit as st

st.set_page_config(page_title="Secretary", page_icon="✉️", layout="wide")

pages = [
    st.Page("pages/home.py", title="Home", icon="🏠", default=True),
    st.Page("pages/clients.py", title="Clients and contacts", icon="🏢"),
    st.Page("pages/projects.py", title="Projects", icon="📁"),
    st.Page("pages/project_fields.py", title="Project fields", icon="🧩"),
    st.Page("pages/message_types.py", title="Message types", icon="📨"),
    st.Page("pages/settings.py", title="Settings", icon="⚙️"),
]
st.navigation(pages).run()
