import os
import tempfile
from dataclasses import replace
from pathlib import Path

import streamlit as st

from secretary.services import backup, cover, letter_style, smtp
from secretary.services import message_types as mts
from secretary.services.settings import (
    SECURITY_MODES,
    SmtpSettings,
    load_smtp,
    save_smtp,
)
from secretary.services.times import uae_time
from secretary.ui.common import (
    WORD_MIME,
    db,
    flash,
    get_engine,
    show_flash,
    show_variable_reference,
    word_bytes,
)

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
        made_at = backup.backup_time(existing[0])
        # the folder name holds the computer's own time; show it as UAE time
        shown = uae_time(made_at.astimezone()) if made_at else existing[0].name
        st.write(f"**Last backup:** {shown}")
        st.caption(f"{len(existing)} backups in this folder.")

# ---- letter templates --------------------------------------------------------
st.subheader("Letter templates")
st.caption(
    "One Word (.docx) or HTML file per language holds the letterhead, stamp and "
    "layout shared by every message type. HTML needs no Word and is the one to use "
    "on a server; keep images inside the file. `{{ recipient }}` is the easiest way "
    "to print who the letter is addressed to. To let the Official / Unofficial choice "
    "hide the stamp, wrap the stamp in `{% if official %} ... {% endif %}` (in a "
    "Word file, put `{%p if official %}` and `{%p endif %}` each in a paragraph of "
    "its own around the stamp). Every variable is in the table below."
)


def _show_letter_report(code: str) -> None:
    """What the uploaded letter uses, and what is wrong with it."""
    report = mts.letter_report(code)
    if report.error:
        st.error(report.error)
        return
    st.caption(
        "Uses: " + ", ".join(f"`{{{{ {n} }}}}`" for n in sorted(report.used))
        if report.used
        else "This letter uses no variables."
    )
    if report.unknown:
        st.warning("Unknown placeholders: " + ", ".join(sorted(report.unknown)))
    if "body" not in report.used:
        st.warning(
            "This letter has no `{{ body }}`, so the letter text would not be "
            "printed. It cannot be used until you add it."
        )
    if "ref" not in report.used:
        st.warning(
            "This letter has no `{{ ref }}`: the reference number will not be printed."
        )
    has_switch = mts.has_stamp_switch(code)
    if letter_style.has_app_stamp(code) and has_switch:
        st.warning(
            "This letter template has its own stamp switch. If the template also "
            "contains the stamp picture, remove it from the file, or letters will "
            "show two stamps."
        )
    elif not has_switch:
        st.warning(
            "This letter has no `{% if official %}` stamp switch, so unofficial "
            "letters will still show the stamp in the file itself."
        )


for code, language in mts.LANGUAGES.items():
    path = mts.letter_path(code)
    with st.container(border=True):
        st.markdown(f"**{language}**")
        if path.exists():
            st.success(
                "Uploaded. Upload again to replace it.", icon=":material/check_circle:"
            )
            _show_letter_report(code)
            st.download_button(
                "Download the current template",
                path.read_bytes(),
                path.name,
                "text/html" if path.suffix == ".html" else WORD_MIME,
                key=f"letter_download_{code}",
                help="Edit the file, then upload it again here.",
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
                mts.store_letter_template(
                    code,
                    upload.getvalue(),
                    "html"
                    if upload.name.lower().endswith((".html", ".htm"))
                    else "docx",
                )
            except ValueError as e:
                st.error(str(e))
            else:
                unknown = mts.letter_report(code).unknown
                note = (
                    f" Unknown placeholders: {', '.join(sorted(unknown))}."
                    if unknown
                    else ""
                )
                flash("success", f"{language} letter template saved." + note)
                st.rerun()

st.markdown("**Variables you can use**")
with db() as session:
    show_variable_reference(session, "settings_vars")

# ---- letter style --------------------------------------------------------------
st.subheader("Letter style")
st.caption(
    "Empty boxes keep the template's own look. Font, size and line spacing change "
    "only the letter text (the part that replaces `{{ body }}`); the letterhead, "
    "headings, header and footer stay as in the template. Changes apply only to "
    "letters made after you press Save."
)


def _number(label: str, value, key: str, step: float):
    return st.number_input(label, value=value, step=step, format="%.1f", key=key)


def _style_inputs(code: str, current: letter_style.Style, g: int):
    """The style form's widgets; returns the values as a Style (without the
    stamp image) and the uploaded file, if any."""
    paper = st.selectbox(
        "Paper",
        [None, *letter_style.PAPERS],
        index=[None, *letter_style.PAPERS].index(current.paper),
        format_func=lambda v: v or "Template's own",
        key=f"style_paper_{code}_{g}",
    )
    margins = {}
    for side, column in zip(
        ("top", "bottom", "left", "right"), st.columns(4), strict=True
    ):
        with column:
            margins[side] = _number(
                f"{side.title()} margin (mm)",
                getattr(current, f"margin_{side}_mm"),
                f"style_margin_{side}_{code}_{g}",
                1.0,
            )
    font = st.selectbox(
        "Font of the letter text",
        [None, *letter_style.FONTS],
        index=[None, *letter_style.FONTS].index(current.font),
        format_func=lambda v: v or "Template's own",
        key=f"style_font_{code}_{g}",
    )
    size = _number(
        "Font size (pt)", current.font_size_pt, f"style_size_{code}_{g}", 0.5
    )
    spacing = _number(
        "Line spacing", current.line_spacing, f"style_spacing_{code}_{g}", 0.1
    )
    upload = st.file_uploader(
        "Stamp image (PNG or JPG, up to 5 MB)",
        type=["png", "jpg", "jpeg"],
        key=f"stamp_upload_{code}_{g}",
    )
    position = st.selectbox(
        "Stamp position",
        letter_style.STAMP_POSITIONS,
        index=letter_style.STAMP_POSITIONS.index(current.stamp_position),
        key=f"stamp_pos_{code}_{g}",
    )
    x = _number("From left (mm)", current.stamp_x_mm, f"stamp_x_{code}_{g}", 1.0)
    y = _number("From top (mm)", current.stamp_y_mm, f"stamp_y_{code}_{g}", 1.0)
    st.caption(
        "With *custom* the stamp is placed exactly this far from the page's left and "
        "top edges. With any other position these move it from there (use a minus "
        "sign to go left or up)."
    )
    width = _number("Width (mm)", current.stamp_width_mm, f"stamp_w_{code}_{g}", 1.0)
    rotation = _number(
        "Rotation (degrees, clockwise)",
        current.stamp_rotation,
        f"stamp_rot_{code}_{g}",
        1.0,
    )
    style = letter_style.Style(
        paper=paper,
        margin_top_mm=margins["top"],
        margin_bottom_mm=margins["bottom"],
        margin_left_mm=margins["left"],
        margin_right_mm=margins["right"],
        font=font,
        font_size_pt=size,
        line_spacing=spacing,
        stamp_position=position,
        stamp_x_mm=x,
        stamp_y_mm=y,
        stamp_width_mm=width,
        stamp_rotation=rotation,
    )
    return style, upload


def _show_style_preview(code: str) -> None:
    shown = st.session_state.get(f"style_preview_{code}")
    if not shown:
        return
    pdf, pdf_error, word, note, new_stamp = shown
    st.caption(
        note + " Shows the values you entered; nothing is saved until you press Save."
    )
    if new_stamp:
        st.image(new_stamp, width=160, caption="New stamp (not saved)")
    if pdf:
        st.pdf(pdf, height=640, key=f"style_pdf_{code}")
    else:
        st.warning(f"The PDF could not be created: {pdf_error}")
    if word:
        st.download_button(
            "Download the Word file",
            word,
            "style-preview.docx",
            WORD_MIME,
            key=f"style_word_{code}",
        )


def _preview(session, code: str, style: letter_style.Style, new_stamp) -> None:
    with tempfile.TemporaryDirectory(prefix="secretary_style_") as tmp:
        try:
            with st.spinner("Creating the PDF..."):
                files, note = mts.render_style_preview(session, code, style, Path(tmp))
        except ValueError as e:  # includes RenderError
            st.session_state.pop(f"style_preview_{code}", None)
            st.error(str(e))
            return
        pdf = files.pdf_path.read_bytes() if files.pdf_path else None
        st.session_state[f"style_preview_{code}"] = (
            pdf,
            files.pdf_error,
            word_bytes(files.docx_path),  # inside the temporary folder
            note,
            new_stamp,
        )


def _save_style(session, code: str, language: str, style: letter_style.Style) -> None:
    try:
        letter_style.save_style(session, code, style, mts.letter_path(code))
        session.commit()
    except ValueError as e:
        session.rollback()
        st.error(str(e))
        return
    st.session_state.pop(f"style_preview_{code}", None)
    flash("success", f"{language} letter style saved.")
    st.rerun()


def _style_box(session, code: str, language: str) -> None:
    g = st.session_state.get("_gen", 0)
    try:
        current = letter_style.load_style(session, code)
    except ValueError as e:
        st.error(str(e))
        current = letter_style.NO_STYLE
    if current.stamp_png:
        st.image(current.stamp_png, width=160, caption="Current stamp")
    with st.form(f"style_form_{code}_{g}"):
        style, upload = _style_inputs(code, current, g)
        preview = st.form_submit_button("Preview", key=f"style_preview_btn_{code}")
        save = st.form_submit_button(
            "Save", type="primary", key=f"style_save_btn_{code}"
        )
    if preview or save:
        try:
            png = (
                letter_style.normalise_stamp(upload.getvalue())
                if upload
                else current.stamp_png
            )
        except ValueError as e:
            st.error(str(e))
        else:
            style = replace(style, stamp_png=png)
            if preview:
                _preview(session, code, style, png if upload else None)
            else:
                _save_style(session, code, language, style)
    if st.button("Reset to template", key=f"style_reset_{code}"):
        letter_style.reset_style(session, code)
        session.commit()
        st.session_state.pop(f"style_preview_{code}", None)
        flash("success", f"{language} letter style reset to the template's own.")
        st.rerun()
    if letter_style.has_app_stamp(code) and st.button(
        "Remove stamp", key=f"stamp_remove_{code}"
    ):
        try:
            letter_style.remove_stamp(code)
        except ValueError as e:
            st.error(str(e))
        else:
            st.session_state.pop(f"style_preview_{code}", None)
            flash("success", f"{language} stamp removed.")
            st.rerun()
    _show_style_preview(code)


for code, language in mts.LANGUAGES.items():
    with st.container(border=True), db() as session:
        st.markdown(f"**{language}**")
        _style_box(session, code, language)

# ---- email cover note --------------------------------------------------------
st.subheader("Email note")
st.caption(
    "The email body is only this short note; the full letter is the attached PDF. "
    "You can use `{{ recipient.name }}`, `{{ ref }}`, `{{ project.name }}` and "
    "`{{ project.client }}`. Leave empty to restore the default."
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
