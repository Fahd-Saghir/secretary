"""Reference numbers.

Each message type has a format made of literal text and tokens, and a scope
that says when its sequence number restarts. The real company format is not
decided yet (PRD 7.6), so nothing is preset: a type with no format falls back
to `<type id>-<sequence>`, e.g. 01-0004.

Tokens:  {client} abbreviation   {type} type id (2 digits)   {yyyy} {yy} {mm} {dd}
         {seq} or {seq:4} (sequence number, zero-padded to the width)
"""

from __future__ import annotations

import datetime as dt
import re

from sqlalchemy import func, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from secretary.db.models import Client, Document, MessageType, RefSequence
from secretary.services.archive import MAX_PART

SCOPES = {
    "continuous": "One continuous sequence",
    "yearly": "Restart every year",
    "client": "Separate sequence per client",
}
DEFAULT_FORMAT = "{type}-{seq:4}"

_TOKEN_RE = re.compile(r"\{(\w+)(?::(\d+))?\}")
_TOKENS = {"client", "type", "yyyy", "yy", "mm", "dd", "seq"}
_FORBIDDEN = re.compile(r'[<>:"/\\|?*{}\x00-\x1f]')  # would break file names
ABBREVIATION_RE = re.compile(r"^[\w-]+$")
MAX_WIDTH = 10


def validate_format(ref_format: str, scope: str) -> str:
    """Return the cleaned format or raise ValueError saying what is wrong."""
    ref_format = ref_format.strip()
    if scope not in SCOPES:
        raise ValueError("Unknown sequence scope.")
    if not ref_format:
        if scope != "continuous":
            raise ValueError("This scope needs a format: enter one.")
        return ""
    literal = _TOKEN_RE.sub("", ref_format)
    if _FORBIDDEN.search(literal):
        raise ValueError(
            "Use only letters, digits and - _ . in the fixed parts of the format "
            "(and {tokens} in braces)."
        )
    found = _TOKEN_RE.findall(ref_format)
    for name, width in found:
        if name not in _TOKENS:
            raise ValueError(f"Unknown token {{{name}}}.")
        if width and (name != "seq" or not 1 <= int(width) <= MAX_WIDTH):
            raise ValueError(f"Only {{seq}} takes a width, from 1 to {MAX_WIDTH}.")
    names = {name for name, _ in found}
    if "seq" not in names:
        raise ValueError("The format must contain {seq}, the sequence number.")
    if scope == "yearly" and not names & {"yyyy", "yy"}:
        raise ValueError("A yearly sequence needs {yyyy} or {yy} in the format.")
    if scope == "client" and "client" not in names:
        raise ValueError("A per-client sequence needs {client} in the format.")
    return ref_format


def _scope_key(message_type: MessageType, client: Client, date: dt.date) -> str:
    return {
        "continuous": "",
        "yearly": str(date.year),
        "client": str(client.id),
    }[message_type.ref_scope]


def _render(
    ref_format: str, message_type: MessageType, client: Client, date: dt.date, seq: int
) -> str:
    if "{client}" in ref_format and not ABBREVIATION_RE.match(client.abbreviation):
        raise ValueError(
            f"Client '{client.name}' needs a short abbreviation (letters, digits, "
            "- or _) for this reference format. Set it under Clients and contacts."
        )
    values = {
        "client": client.abbreviation,
        "type": f"{message_type.id:02d}",
        "yyyy": f"{date.year:04d}",
        "yy": f"{date.year % 100:02d}",
        "mm": f"{date.month:02d}",
        "dd": f"{date.day:02d}",
    }

    def token(match: re.Match) -> str:
        name, width = match.groups()
        if name == "seq":
            return str(seq).zfill(int(width or 1))
        return values[name]

    ref = _TOKEN_RE.sub(token, ref_format)
    if len(ref) > MAX_PART:  # archive file names are cut at this length
        raise ValueError(
            f"The reference {ref} would be longer than {MAX_PART} characters."
        )
    return ref


def example(ref_format: str, scope: str) -> str:
    """A sample ref for the settings screen."""
    ref_format = validate_format(ref_format, scope) or DEFAULT_FORMAT
    sample_type = MessageType(id=1, ref_scope=scope)
    sample_client = Client(id=1, name="Sample", abbreviation="ACME")
    return _render(ref_format, sample_type, sample_client, dt.date.today(), 1)


def _format_of(message_type: MessageType) -> str:
    return message_type.ref_format or DEFAULT_FORMAT


def _taken(session: Session, ref: str) -> bool:
    """Refs must be unique ignoring case, because Windows file names are."""
    return (
        session.scalar(
            select(Document.id).where(func.lower(Document.ref) == ref.lower())
        )
        is not None
    )


MAX_SKIPS = 10_000


def suggest_ref(
    session: Session, message_type: MessageType, client: Client, date: dt.date
) -> str:
    """The ref the next send would get. Nothing is reserved."""
    last = (
        session.scalar(
            select(RefSequence.last_value).where(
                RefSequence.message_type_id == message_type.id,
                RefSequence.scope_key == _scope_key(message_type, client, date),
            )
        )
        or 0
    )
    for sequence in range(last + 1, last + 1 + MAX_SKIPS):
        ref = _render(_format_of(message_type), message_type, client, date, sequence)
        if not _taken(session, ref):
            return ref
    raise ValueError("No free reference number was found; check the reference format.")


def reserve_ref(
    session: Session, message_type: MessageType, client: Client, date: dt.date
) -> str:
    """Take the next free ref. Each number is taken with a single UPDATE, so two
    callers never get the same one, and a number whose ref already exists (after
    a format or scope change, or a shared abbreviation) is skipped. The caller
    must commit; a reserved ref is never handed out again."""
    key = _scope_key(message_type, client, date)
    session.execute(
        insert(RefSequence)
        .values(message_type_id=message_type.id, scope_key=key, last_value=0)
        .on_conflict_do_nothing()
    )
    for _ in range(MAX_SKIPS):
        sequence = session.execute(
            update(RefSequence)
            .where(
                RefSequence.message_type_id == message_type.id,
                RefSequence.scope_key == key,
            )
            .values(last_value=RefSequence.last_value + 1)
            .returning(RefSequence.last_value)
        ).scalar_one()
        ref = _render(_format_of(message_type), message_type, client, date, sequence)
        if not _taken(session, ref):
            return ref
    raise ValueError("No free reference number was found; check the reference format.")
