"""App settings stored in the database (secrets are NOT stored here)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from sqlalchemy import select
from sqlalchemy.orm import Session

from secretary.db.models import Setting
from secretary.services.directory import valid_email

SECURITY_MODES = ("ssl", "starttls", "none")


@dataclass
class SmtpSettings:
    host: str = ""
    port: int = 465
    security: str = "ssl"
    username: str = ""
    sender_name: str = ""
    sender_address: str = ""
    bcc_address: str = ""

    def validate(self) -> None:
        if not self.host.strip():
            raise ValueError("SMTP host is required.")
        if not 1 <= int(self.port) <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        if self.security not in SECURITY_MODES:
            raise ValueError(f"Security must be one of {', '.join(SECURITY_MODES)}.")
        if not valid_email(self.sender_address):
            raise ValueError("A valid sender address is required.")
        if self.bcc_address.strip() and not valid_email(self.bcc_address):
            raise ValueError("The BCC address is not a valid email address.")

    @property
    def login(self) -> str:
        """Account used to log in; falls back to the sender address."""
        return self.username.strip() or self.sender_address.strip()


def _key(name: str) -> str:
    return f"smtp.{name}"


def load_smtp(session: Session) -> SmtpSettings:
    stored = dict(session.execute(select(Setting.key, Setting.value)).all())
    settings = SmtpSettings()
    for f in fields(SmtpSettings):
        value = stored.get(_key(f.name), "")
        if value == "":
            continue
        if f.type in (int, "int"):
            if not (
                value.isascii() and value.isdigit()
            ):  # damaged value: fall back to the default
                continue
            value = int(value)
        setattr(settings, f.name, value)
    return settings


def save_smtp(session: Session, settings: SmtpSettings) -> None:
    settings.validate()
    for name, value in asdict(settings).items():
        row = session.get(Setting, _key(name))
        if row is None:
            session.add(Setting(key=_key(name), value=str(value)))
        else:
            row.value = str(value)
    session.flush()
