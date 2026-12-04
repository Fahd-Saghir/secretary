"""Reference numbers.

The real format is not decided yet (PRD 7.6), so for now a ref is just the
message type id plus a per-type sequence number. Everything that needs a ref
goes through `suggest_ref` and `reserve_ref`; only `_format` changes when the
real format is known.
"""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from secretary.db.models import MessageType, RefSequence


def _format(message_type: MessageType, sequence: int) -> str:
    return f"{message_type.id:02d}-{sequence:04d}"


def suggest_ref(session: Session, message_type: MessageType) -> str:
    """The ref the next send would get. Nothing is reserved."""
    last = session.scalar(
        select(RefSequence.last_value).where(
            RefSequence.message_type_id == message_type.id
        )
    )
    return _format(message_type, (last or 0) + 1)


def reserve_ref(session: Session, message_type: MessageType) -> str:
    """Take the next ref. A single UPDATE, so two callers never get the same one.
    The caller must commit; a reserved ref is never handed out again."""
    session.execute(
        insert(RefSequence)
        .values(message_type_id=message_type.id, last_value=0)
        .on_conflict_do_nothing()
    )
    sequence = session.execute(
        update(RefSequence)
        .where(RefSequence.message_type_id == message_type.id)
        .values(last_value=RefSequence.last_value + 1)
        .returning(RefSequence.last_value)
    ).scalar_one()
    return _format(message_type, sequence)
