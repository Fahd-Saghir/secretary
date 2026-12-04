import streamlit as st

from secretary.services import backup, smtp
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
st.subheader("Password")
login = current.login
if not login:
    st.info("Save the settings first, then add the password to the credential store.")
elif smtp.password_is_set(login):
    st.success(f"A password is stored for {login}.")
else:
    st.warning(smtp.credential_hint(login))
with st.expander("How to store the password"):
    st.markdown(
        "The password is kept in the Windows credential store, never in a file. "
        "Open a terminal in the project folder and run:\n\n"
        f"```\nuv run keyring set {smtp.KEYRING_SERVICE} <login>\n```\n\n"
        "It asks for the password (typing is hidden). Use the same login shown above."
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
