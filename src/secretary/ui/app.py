import streamlit as st

import secretary

st.set_page_config(page_title="Secretary", page_icon="✉️", layout="wide")

st.title("Secretary")
st.caption(f"Version {secretary.__version__}")
st.info("Setup complete. Features arrive milestone by milestone (see docs/PRD.md).")
