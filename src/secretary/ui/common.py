"""Helpers shared by the Streamlit pages."""

from __future__ import annotations

import datetime as dt
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

import streamlit as st
from sqlalchemy.orm import Session

from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import CustomFieldDef, Document
from secretary.services import archive, backup, sending


@st.cache_resource
def get_engine():
    engine = make_engine()
    init_db(engine)
    return engine


@contextmanager
def db() -> Iterator[Session]:
    with session_scope(get_engine()) as session:
        yield session


AUTO_BACKUP_CHECK_SECONDS = 600


def auto_backup() -> None:
    """Back up in the background of normal use: at most one check every ten
    minutes per browser session, and a backup only when the last is over a day
    old. Failures are not raised; Send shows the backup warning instead."""
    now = time.monotonic()
    last = st.session_state.get("_auto_backup_checked")
    if last is not None and now - last < AUTO_BACKUP_CHECK_SECONDS:
        return
    st.session_state["_auto_backup_checked"] = now
    try:
        with db() as session:
            if backup.is_due(session):
                with st.spinner("Making the daily backup..."):
                    backup.run_backup(get_engine(), backup.load_folder(session))
    except ValueError:
        pass  # e.g. drive unplugged: Send shows the backup warning
    except Exception:
        logging.getLogger(__name__).exception("Automatic backup failed")


def flash(kind: str, message: str) -> None:
    """Remember a message across the rerun that follows a form submit."""
    # every flash follows a saved change: forget table selections and pickers
    # (on the Clients page that resets all three tabs together)
    st.session_state["_gen"] = st.session_state.get("_gen", 0) + 1
    st.session_state.pop("export_xlsx", None)
    st.session_state["_flash"] = (kind, message)


def show_flash() -> None:
    """Show the message left by flash(). Also as a toast: the page keeps its
    scroll position after a rerun, so a banner at the top can be out of sight."""
    kind, message = st.session_state.pop("_flash", (None, None))
    if kind == "success":
        st.success(message)
        st.toast(message, icon=":material/check_circle:")
    elif kind == "error":
        st.error(message)
        st.toast(message, icon=":material/error:", duration="long")


def confirm_delete(key: str, what: str) -> bool:
    """A Delete button that asks "are you sure?" first. True once confirmed."""
    if st.button(f"Delete {what}", icon=":material/delete:", key=f"{key}_ask"):
        st.session_state[key] = True
    if not st.session_state.get(key):
        return False
    st.warning(f"Delete {what} permanently? This cannot be undone.")
    yes, no = st.columns(2)
    if yes.button("Yes, delete", type="primary", key=f"{key}_yes"):
        st.session_state.pop(key)
        return True
    if no.button("Cancel", key=f"{key}_no"):
        st.session_state.pop(key)
        st.rerun()
    return False


def render_custom_field(definition: CustomFieldDef, current: str = "", key: str = ""):
    """Render the input widget for a custom field and return its raw value."""
    label = definition.label + (" *" if definition.required else "")
    value = current or definition.default
    widget_key = f"{key}_{definition.key}"
    if definition.field_type == "long_text":
        return st.text_area(label, value=value, key=widget_key)
    if definition.field_type == "date":
        try:
            initial = dt.date.fromisoformat(value) if value else None
        except ValueError:
            initial = None
        return st.date_input(label, value=initial, key=widget_key, format="YYYY-MM-DD")
    if definition.field_type == "dropdown":
        options = [""] + list(definition.options)
        index = options.index(value) if value in options else 0
        return st.selectbox(label, options, index=index, key=widget_key)
    return st.text_input(label, value=value, key=widget_key)


def show_document_details(doc: Document) -> None:
    """Status, recipients, text and downloads for one sent (or failed) document."""
    st.write(f"**Status:** {sending.STATUS_LABELS.get(doc.status, doc.status)}")
    if doc.status == "pending":
        st.warning(
            "This send was interrupted (the program stopped while sending). "
            "Check with the recipient before sending again."
        )
    if doc.error:
        st.error(doc.error)
    st.write(f"**Subject:** {doc.subject}")
    st.write(f"**To:** {', '.join(doc.to_addresses)}")
    if doc.cc_addresses:
        st.write(f"**CC:** {', '.join(doc.cc_addresses)}")
    st.write(f"**BCC:** {doc.bcc_address or '(none)'}")
    st.text(doc.body)
    for label, relative, mime in (
        ("Download PDF", doc.pdf_file, "application/pdf"),
        (
            "Download HTML file"
            if doc.docx_file.endswith(".html")
            else "Download Word file",
            doc.docx_file,
            "application/octet-stream",
        ),
    ):
        path = archive.absolute(relative)
        if relative and path.exists():
            st.download_button(
                label, path.read_bytes(), path.name, mime, key=f"{label}_{doc.id}"
            )
