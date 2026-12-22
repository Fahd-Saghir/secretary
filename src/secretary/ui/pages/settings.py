import os

import streamlit as st

from secretary.services import backup, cover, custom_fields, smtp
from secretary.services import message_types as mts
from secretary.services.settings import (
    SECURITY_MODES,
    SmtpSettings,
    load_smtp,
    save_smtp,
)
from secretary.ui.common import db, flash, get_engine, show_flash

st.title("Settings")
show_flash()
st.subheader("Email (SMTP)")

with db() as session:
    current = load_smtp(session)

with st.form("smtp_form"):
    host = st.text_input(
        "SMTP host", value=current.host, placeholder="smtp.company.com"
    )
    col1, col2 = st.columns(2)
    port = col1.number_input("Port", 1, 65535, value=int(current.port))
    security = col2.selectbox(
        "Security",
        SECURITY_MODES,
        index=SECURITY_MODES.index(current.security),
        help="ssl = port 465, starttls = port 587, none = no encryption",
    )
    sender_name = st.text_input("Sender name", value=current.sender_name)
    sender_address = st.text_input("Sender address", value=current.sender_address)
    username = st.text_input(
        "Login username",
        value=current.username,
        help="Leave empty to use the sender address",
    )
    bcc_address = st.text_input(
        "BCC address",
        value=current.bcc_address,
        help="Every email is also sent to this address",
    )
    saved = st.form_submit_button("Save settings")

if saved:
    new = SmtpSettings(
        host=host.strip(),
        port=int(port),
        security=security,
        username=username.strip(),
        sender_name=sender_name.strip(),
        sender_address=sender_address.strip(),
        bcc_address=bcc_address.strip(),
    )
    try:
        with db() as session:
            save_smtp(session, new)
        flash("success", "Settings saved.")
        st.rerun()
    except ValueError as e:
        st.error(str(e))

# ---- password status and test ------------------------------------------------
st.subheader("Email password")
login = current.login
if os.environ.get("SECRETARY_SMTP_PASSWORD"):
    st.info("The email password is supplied by the server's configuration.")
elif not login:
    st.info("Save the email settings above first, then enter the password here.")
else:
    if smtp.password_is_set(login):
        st.success(f"A password is stored for {login}.")
    else:
        st.warning(f"No password is stored yet for {login}.")
    with st.form("password_form", clear_on_submit=True):
        new_password = st.text_input(
            "Email password",
            type="password",
            help="For Gmail, use an app password (Google account > Security > "
            "App passwords), not your normal password.",
        )
        if st.form_submit_button("Save password"):
            try:
                smtp.set_password(login, new_password)
            except ValueError as e:
                st.error(str(e))
            else:
                flash("success", "Password saved in the Windows credential store.")
                st.rerun()
    st.caption(
        "The password is kept in the Windows credential store, never in a file "
        "or in the backups."
    )

st.subheader("Test")
test_to = st.text_input("Send a test email to", value=current.sender_address)
if st.button("Send test email"):
    try:
        smtp.send_test_email(current, test_to.strip())
        st.success(f"Test email sent to {test_to.strip()}.")
    except (ValueError, smtp.MissingPasswordError) as e:
        st.error(str(e))
    except Exception as e:  # noqa: BLE001 - show any network/auth/TLS error to the user
        st.error(f"Could not send: {e}")


# ---- backup ------------------------------------------------------------------
st.subheader("Backup")
st.caption(
    "Copies the database, the archive of sent documents and the uploaded templates "
    "into a new dated folder. Old backups are never deleted. Use a folder on another "
    "drive or a USB stick."
)
with db() as session:
    backup_folder = backup.load_folder(session)
with st.form("backup_form"):
    folder_text = st.text_input(
        "Backup folder", value=backup_folder, placeholder="D:\\Secretary backups"
    )
    folder_saved = st.form_submit_button("Save folder")
if folder_saved:
    try:
        with db() as session:
            backup.save_folder(session, folder_text)
        flash("success", "Backup folder saved.")
        st.rerun()
    except ValueError as e:
        st.error(str(e))
if backup_folder:
    if st.button("Back up now"):
        with st.spinner("Backing up..."):
            try:
                made = backup.run_backup(get_engine(), backup_folder)
            except ValueError as e:
                st.error(str(e))
            else:
                st.success(f"Backup saved to {made}")
    existing = backup.list_backups(backup_folder)
    if existing:
        st.write(
            f"**Last backup:** {backup.backup_time(existing[0]) or existing[0].name}"
        )
        st.caption(f"{len(existing)} backups in this folder.")

# ---- letter templates --------------------------------------------------------
st.subheader("Letter templates")
_LETTER_FIELDS = ", ".join(
    f"`{{{{ {key} }}}}`" for key, _ in mts.PLACEHOLDERS if key != "contacts"
)
st.caption(
    "One Word (.docx) or HTML file per language holds the letterhead, stamp and "
    "layout shared by every message type. HTML needs no Word and is the one to use "
    "on a server; keep images inside the file. Put these placeholders in it: "
    + _LETTER_FIELDS
    + ", `{{ date_iso }}`, `{{ subject }}` and `{{ body }}`. `{{ recipient }}` is "
    "the easiest way to print who the letter is addressed to. To let the Official / "
    "Unofficial choice hide the stamp, wrap the stamp in `{% if official %} ... "
    "{% endif %}` (in a Word file, put `{%p if official %}` and `{%p endif %}` each "
    "in a paragraph of its own around the stamp)."
)
for code, language in mts.LANGUAGES.items():
    path = mts.letter_path(code)
    with st.container(border=True):
        st.markdown(f"**{language}**")
        if path.exists():
            st.success(
                "Uploaded. Upload again to replace it.", icon=":material/check_circle:"
            )
            if not mts.has_stamp_switch(code):
                st.warning(
                    "This letter has no `{% if official %}` stamp switch, so "
                    "unofficial letters will still show the stamp."
                )
        else:
            st.info("Not uploaded. Needed only if a message type uses this language.")
        upload = st.file_uploader(
            f"{language} letter (.docx or .html)",
            type=["docx", "html"],
            key=f"letter_{code}",
            label_visibility="collapsed",
        )
        if upload is not None and st.button(
            "Use this file", key=f"letter_use_{code}", type="primary"
        ):
            try:
                used = mts.store_letter_template(
                    code,
                    upload.getvalue(),
                    "html"
                    if upload.name.lower().endswith((".html", ".htm"))
                    else "docx",
                )
            except ValueError as e:
                st.error(str(e))
            else:
                unknown = used - custom_fields.RESERVED_KEYS
                note = (
                    f" Unknown placeholders: {', '.join(sorted(unknown))}."
                    if unknown
                    else ""
                )
                flash("success", f"{language} letter template saved." + note)
                st.rerun()

# ---- email cover note --------------------------------------------------------
st.subheader("Email note")
st.caption(
    "The email body is only this short note; the full letter is the attached PDF. "
    "You can use `{{ contact.title }}`, `{{ contact.name }}`, `{{ authority.name }}`, "
    "`{{ ref }}`, `{{ project.name }}` and `{{ client.name }}`. Leave empty to "
    "restore the default."
)
for code, language in mts.LANGUAGES.items():
    with st.form(f"cover_{code}", border=True):
        note = st.text_area(
            language,
            value=cover.get_cover_note(code),
            height=140,
            key=f"cover_text_{code}",
        )
        if st.form_submit_button("Save"):
            try:
                cover.save_cover_note(code, note)
            except ValueError as e:
                st.error(str(e))
            else:
                flash("success", f"{language} email note saved.")
                st.rerun()
