import streamlit as st

from secretary.ui import style
from secretary.ui.common import auto_backup

st.set_page_config(page_title="Secretary", page_icon="✉️", layout="wide")
style.apply()
auto_backup()

pages = {
    "Write": [
        st.Page("pages/send.py", title="Create a letter", icon="✉️", default=True),
    ],
    "History": [
        st.Page("pages/timeline.py", title="Timeline", icon="🕘"),
        st.Page("pages/send_log.py", title="Send log", icon="📜"),
        st.Page("pages/invoices.py", title="Invoices", icon="💰"),
    ],
    "Set up": [
        st.Page("pages/clients.py", title="Clients, projects, authorities", icon="🏢"),
        st.Page("pages/message_types.py", title="Message types", icon="📨"),
        st.Page("pages/project_fields.py", title="Project fields", icon="🧩"),
        st.Page("pages/settings.py", title="Settings", icon="⚙️"),
    ],
}
st.navigation(pages).run()
