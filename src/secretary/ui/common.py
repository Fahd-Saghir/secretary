"""Helpers shared by the Streamlit pages."""

from __future__ import annotations

import datetime as dt
import logging
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import streamlit as st
from sqlalchemy.orm import Session

from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import CustomFieldDef, Document
from secretary.services import (
    archive,
    backup,
    custom_fields,
    documents,
    sending,
    uploads,
    variables,
    word_copy,
)
from secretary.services.times import uae_time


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
    # (on the directory page that resets both lists together)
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


def _plural(kind: str) -> str:
    return kind + "s"


def delete_selected(
    session: Session,
    records: list,
    kind: str,
    delete: Callable[[Session, Any], None],
    *,
    key: str,
) -> None:
    """Delete one or many records, after one "are you sure?" that lists them.

    Use it under any table whose rows can be selected: pass the selected records,
    what they are called ("project") and the function that deletes one record.
    `delete` must raise ValueError, before it changes anything, for a record that
    may not be deleted: that record is kept and reported, the others still go.
    The page is rerun after the deletion, with a message saying what happened.
    """
    if not records:
        return
    ids = tuple(r.id for r in records)
    count = len(records)
    label = (
        f"Delete {kind} {records[0].name}"
        if count == 1
        else f"Delete {count} selected {_plural(kind)}"
    )
    if st.button(label, icon=":material/delete:", key=f"{key}_ask"):
        st.session_state[key] = ids
    if st.session_state.get(key) != ids:  # nothing asked, or the selection changed
        return
    shown = [r.name for r in records[:15]]
    if count > len(shown):
        shown.append(f"... and {count - len(shown)} more")
    st.warning(
        "Delete permanently? This cannot be undone.\n\n"
        + "\n".join(f"- {n}" for n in shown)
    )
    yes, no = st.columns(2)
    if no.button("Cancel", key=f"{key}_no"):
        st.session_state.pop(key)
        st.rerun()
    if not yes.button("Yes, delete", type="primary", key=f"{key}_yes"):
        return
    st.session_state.pop(key)
    deleted, refused = 0, []
    for record in records:
        try:
            delete(session, record)
            deleted += 1
        except ValueError as e:
            refused.append(str(e))
    session.commit()
    noun = kind if deleted == 1 else _plural(kind)
    done = f"Deleted {deleted} {noun}." if deleted else ""
    if refused:
        flash("error", " ".join([done, *refused]).strip())
    else:
        flash("success", done)
    st.rerun()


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


WORD_MIME = uploads.MIME["docx"]


def word_bytes(source) -> bytes | None:
    """An editable .docx of the letter file `source` (Word letters as they are,
    HTML letters converted), or None when there is none or it cannot be made."""
    if not source or not Path(source).exists():
        return None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            made = word_copy.make_word_copy(source, Path(tmp) / "letter.docx")
            return made.read_bytes()
    except (ValueError, OSError):
        logging.getLogger(__name__).exception("Word copy failed for %s", source)
        return None


def show_variable_reference(session: Session, key: str) -> None:
    """The table of every variable, with a search box and an Excel download.
    Not for use inside a form: the search and the download act at once."""
    query = st.text_input("Search variables", key=f"{key}_search")
    rows = variables.reference_rows(
        [
            (d.key, d.label, documents.sample_value(d))
            for d in custom_fields.list_definitions(session, "project")
        ]
    )
    shown = variables.search(rows, query)
    if shown:
        st.dataframe(shown, hide_index=True, width="stretch")
    else:
        st.info("No variable matches.")
    st.download_button(
        "Download as Excel",
        variables.to_xlsx(rows),
        "secretary-variables.xlsx",
        key=f"{key}_xlsx",
    )


def show_document_details(session: Session, doc: Document) -> None:
    """Status, recipient, text, downloads and uploaded files of one letter."""
    st.write(f"**Status:** {sending.STATUS_LABELS.get(doc.status, doc.status)}")
    if doc.status == "pending":
        st.warning(
            "This send was interrupted (the program stopped while sending). "
            "Check with the recipient before sending again."
        )
    if doc.error:
        st.error(doc.error)
    st.write(f"**Subject:** {doc.subject}")
    if doc.recipient:
        st.write(f"**Recipient:** {doc.recipient.name}")
    st.write(f"**To:** {', '.join(doc.to_addresses)}")
    if doc.cc_addresses:
        st.write(f"**CC:** {', '.join(doc.cc_addresses)}")
    st.write(f"**BCC:** {doc.bcc_address or '(none)'}")
    st.text(doc.body)
    pdf_path = archive.absolute(doc.pdf_file)
    if doc.pdf_file and pdf_path.exists():
        st.download_button(
            "Download PDF",
            pdf_path.read_bytes(),
            pdf_path.name,
            "application/pdf",
            key=f"Download PDF_{doc.id}",
        )
    source = archive.absolute(doc.docx_file) if doc.docx_file else None
    if word := word_bytes(source):
        st.download_button(
            "Download Word file (to edit)",
            word,
            Path(doc.docx_file).stem + ".docx",
            WORD_MIME,
            key=f"Download Word file_{doc.id}",
        )
    _show_uploads(session, doc)


def _size_text(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{max(1, round(size / 1024))} KB"


def _show_uploads(session: Session, doc: Document) -> None:
    """The files uploaded to a letter, and the picker to add one. They cannot be
    deleted: the letter's record only ever grows."""
    files = uploads.list_uploads(session, doc)
    if files:
        st.markdown("**Uploaded files**")
    else:
        st.caption("No files uploaded yet.")
    for item in files:
        st.text(
            f"{item.original_name} ({_size_text(item.size)}, "
            f"{uae_time(item.uploaded_at):%d/%m/%Y %H:%M})"
        )
        path = archive.absolute(item.file)
        if path.exists():
            st.download_button(
                "Download",
                data=path.read_bytes,
                file_name=item.original_name,
                mime=uploads.MIME[path.suffix.lstrip(".").lower()],
                key=f"upload_get_{item.id}",
            )
        else:
            st.caption("This file is missing from the archive.")
    chosen = st.file_uploader(
        "Add a file to this letter (PDF, Word, JPG or PNG, up to 20 MB)",
        type=list(uploads.MIME),
        max_upload_size=20,
        key=f"upload_{doc.id}_{st.session_state.get('_gen', 0)}",
    )
    if st.button("Upload", key=f"upload_do_{doc.id}"):
        _upload_chosen(session, doc, chosen)
    st.caption("Uploaded files cannot be deleted.")


def _upload_chosen(session: Session, doc: Document, chosen) -> None:
    if chosen is None:
        st.error("Choose a file first.")
        return
    # Streamlit can stop a run at any st call, so remember stored files in a plain
    # set, fetched before the upload: a double click must not store a file twice.
    stored = st.session_state.setdefault("_stored_uploads", set())
    if chosen.file_id not in stored:
        try:
            uploads.add_upload(session, doc, chosen.name, chosen.getvalue())
        except ValueError as e:
            st.error(str(e))
            return
        stored.add(chosen.file_id)  # no st call between the commit and this line
    flash("success", f"The file was added to {doc.ref}.")
    st.rerun()
