"""App settings stored in the database (secrets are NOT stored here)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from sqlalchemy.orm import Session

from secretary.db.models import Setting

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
        if "@" not in self.sender_address:
            raise ValueError("A valid sender address is required.")

    @property
    def login(self) -> str:
        """Account used to log in; falls back to the sender address."""
        return self.username.strip() or self.sender_address.strip()


def _key(name: str) -> str:
    return f"smtp.{name}"


def load_smtp(session: Session) -> SmtpSettings:
    settings = SmtpSettings()
    for f in fields(SmtpSettings):
        row = session.get(Setting, _key(f.name))
        if row is not None and row.value != "":
            value = int(row.value) if f.type in (int, "int") else row.value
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
