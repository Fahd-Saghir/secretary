"""Look and feel: brand colours (set in cli.py) plus a little CSS polish."""

import streamlit as st

BRAND = "#1a3d7c"  # the blue of the company letterhead

_CSS = f"""
<style>
.stApp, .stApp p, .stApp label, .stApp h1, .stApp h2, .stApp h3,
.stApp input, .stApp textarea, .stApp button {{
    font-family: "Segoe UI", "Inter", Tahoma, "Noto Sans Arabic", "Noto Sans",
        system-ui, sans-serif;
}}
.block-container {{ padding-top: 2.2rem; max-width: 1180px; }}

/* page title with a brand rule */
h1 {{
    color: {BRAND};
    font-weight: 700;
    font-size: 1.9rem !important;
    padding-bottom: .4rem;
    border-bottom: 3px solid {BRAND}22;
    margin-bottom: .6rem;
}}
h2, h3 {{ color: {BRAND}; font-weight: 650; }}

/* sidebar: navy even when the app was not started through `secretary`
   (the theme options are then missing and Streamlit falls back to its own) */
[data-testid="stSidebar"] {{ background: #14305f; }}
[data-testid="stSidebar"], [data-testid="stSidebar"] * {{ color: #ffffff; }}
[data-testid="stSidebarNav"] a {{ border-radius: .5rem; }}
[data-testid="stSidebarNav"] a[aria-current="page"] {{ background: #ffffff26; }}
[data-testid="stSidebarNav"] a:hover {{ background: #ffffff14; }}
[data-testid="stSidebarNav"]::before {{
    content: "Secretary";
    display: block;
    padding: 1.1rem 1rem .6rem 1rem;
    font-size: 1.45rem;
    font-weight: 750;
    letter-spacing: .02em;
}}

/* cards: forms, expanders, metrics, tables */
[data-testid="stForm"], [data-testid="stExpander"] {{
    border: 1px solid #d8e0ee;
    border-radius: .7rem;
    background: #ffffff;
}}
[data-testid="stMetric"] {{
    background: #eef2f8;
    border: 1px solid #d8e0ee;
    border-radius: .7rem;
    padding: .8rem 1rem;
}}
[data-testid="stDataFrame"] {{
    border: 1px solid #d8e0ee;
    border-radius: .6rem;
    overflow: hidden;
}}

/* buttons and tabs */
.stButton > button, .stDownloadButton > button, [data-testid="stFormSubmitButton"] > button {{
    border-radius: .55rem;
    font-weight: 600;
    padding: .45rem 1.1rem;
}}
button[kind="primary"] {{ box-shadow: 0 1px 2px #1a3d7c44; }}
[data-baseweb="tab-list"] {{ gap: .4rem; }}
[data-baseweb="tab"] {{ font-weight: 600; }}

/* inputs */
[data-baseweb="input"], [data-baseweb="select"] > div, textarea {{
    border-radius: .5rem !important;
}}
[data-testid="stAlert"] {{ border-radius: .6rem; }}
</style>
"""


def apply() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)
