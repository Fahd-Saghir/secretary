"""Each page renders without errors against a fresh data folder."""

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import secretary.ui

PAGES = Path(secretary.ui.__file__).parent / "pages"
NAMES = [
    "send",
    "timeline",
    "send_log",
    "invoices",
    "clients",
    "projects",
    "project_fields",
    "message_types",
    "settings",
]


@pytest.fixture(autouse=True)
def fresh_data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


@pytest.mark.parametrize("name", NAMES)
def test_page_renders(name):
    at = AppTest.from_file(str(PAGES / f"{name}.py"), default_timeout=30).run()
    assert not at.exception


def test_add_message_type_flow():
    at = AppTest.from_file(str(PAGES / "message_types.py"), default_timeout=30).run()
    at.text_input[0].input("NOC")
    at.button[0].click().run()
    assert not at.exception
    assert not at.error
    at = at.run()
    assert not at.exception
    # the new type is selectable and reported as not ready (no template yet)
    assert any("Not ready to send" in w.value for w in at.warning)


def test_add_client_flow():
    at = AppTest.from_file(str(PAGES / "clients.py"), default_timeout=30).run()
    at.text_input[0].input("Acme Co")
    at.text_input[1].input("acme")
    at.button[0].click().run()
    assert not at.exception
    assert not at.error
    at = at.run()
    assert at.selectbox[0].value is not None  # client now selectable
