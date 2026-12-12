"""Sending email over SMTP. The password lives in the Windows credential store."""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, getaddresses

import keyring
from keyring.errors import KeyringError

from secretary.services.settings import SmtpSettings

KEYRING_SERVICE = "secretary-smtp"
TIMEOUT_SECONDS = 20


class MissingPasswordError(RuntimeError):
    """No SMTP password found in the credential store."""


def credential_hint(login: str) -> str:
    return (
        f"No email password is stored for '{login}'. "
        "Enter it under Settings > Email password."
    )


class SmtpSendError(RuntimeError):
    """The message was delivered to some recipients but refused for others.
    `refused` lists the failed addresses; do not simply resend to everyone."""

    def __init__(self, refused: list[str]):
        self.refused = refused
        super().__init__(
            "Sent, but the server refused these recipients: " + ", ".join(refused)
        )


class SmtpUncertainError(RuntimeError):
    """The connection failed after the message was handed over, so it may or may
    not have been delivered. Do not simply resend."""


def get_password(login: str) -> str | None:
    if not login:
        return None
    from_env = os.environ.get("SECRETARY_SMTP_PASSWORD")  # servers / Docker
    if from_env:
        return from_env
    try:
        return keyring.get_password(KEYRING_SERVICE, login)
    except KeyringError as e:
        raise MissingPasswordError(
            f"The Windows credential store could not be read: {e}"
        ) from e


def set_password(login: str, password: str) -> None:
    """Keep the password in the Windows credential store (never in a file)."""
    if not login:
        raise ValueError("Save the email settings first.")
    if not password:
        raise ValueError("Type the password first.")
    try:
        keyring.set_password(KEYRING_SERVICE, login, password)
    except KeyringError as e:
        raise ValueError(
            f"The password could not be saved in the Windows credential store: {e}"
        ) from None


def password_is_set(login: str) -> bool:
    try:
        return bool(get_password(login))
    except MissingPasswordError:
        return False


def build_message(
    settings: SmtpSettings,
    to: list[str],
    subject: str,
    body: str,
    cc: list[str] | None = None,
    html: str | None = None,
    rtl: bool = False,
    pdf: tuple[str, bytes] | None = None,
) -> EmailMessage:
    """Build a UTF-8 message (Arabic safe). BCC is not a header: pass it to
    send_message(), which puts it in the envelope only."""
    msg = EmailMessage()
    msg["From"] = formataddr((settings.sender_name, settings.sender_address))
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = subject
    msg.set_content(body)
    if html is not None:
        direction = ' dir="rtl"' if rtl else ""
        msg.add_alternative(f"<div{direction}>{html}</div>", subtype="html")
    if pdf is not None:  # (filename, content)
        msg.add_attachment(
            pdf[1], maintype="application", subtype="pdf", filename=pdf[0]
        )
    return msg


def _envelope_recipients(settings: SmtpSettings, msg: EmailMessage) -> list[str]:
    """To + Cc + the configured BCC address, de-duplicated. The BCC address is
    only in the envelope, never in a header."""
    found = getaddresses((msg.get_all("To") or []) + (msg.get_all("Cc") or []))
    addresses = [addr for _name, addr in found if addr]
    if settings.bcc_address:
        addresses.append(settings.bcc_address)
    unique = list({a.lower(): a for a in addresses}.values())
    if not unique:
        raise ValueError("No recipients.")
    return unique


def send_message(settings: SmtpSettings, msg: EmailMessage) -> None:
    """Send a message built by build_message(). The configured BCC address is
    always added. Raises on any failure, including partly refused recipients."""
    password = get_password(settings.login)
    if not password:
        raise MissingPasswordError(credential_hint(settings.login))
    recipients = _envelope_recipients(settings, msg)

    context = ssl.create_default_context()
    if settings.security == "ssl":
        server = smtplib.SMTP_SSL(
            settings.host, settings.port, timeout=TIMEOUT_SECONDS, context=context
        )
    else:
        server = smtplib.SMTP(settings.host, settings.port, timeout=TIMEOUT_SECONDS)
    with server:
        if settings.security == "starttls":
            server.starttls(context=context)
        server.login(settings.login, password)
        try:
            refused = server.send_message(
                msg, from_addr=settings.sender_address, to_addrs=recipients
            )
        except (smtplib.SMTPServerDisconnected, TimeoutError, ConnectionError) as e:
            raise SmtpUncertainError(
                f"The connection was lost while sending ({type(e).__name__}). "
                "The message may have been delivered; check the BCC copy before "
                "sending it again."
            ) from e
    if refused:
        raise SmtpSendError(sorted(refused))


def send_test_email(settings: SmtpSettings, to: str) -> None:
    settings.validate()
    msg = build_message(
        settings,
        to=[to],
        subject="Secretary test email",
        body="If you can read this, Secretary can send email from this account.",
    )
    send_message(settings, msg)
