"""Reference numbers.

One fixed scheme for every message: SRM/<project code>/<number>, where the
number counts the messages of that project (across all message types), e.g.
SRM/R18/011. Each project has its own counter, so a project needs a code.
"""

from __future__ import annotations

import re

from sqlalchemy import func, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from secretary.db.models import Document, Project, ProjectRefSequence
from secretary.services.archive import MAX_PART

PREFIX = "SRM"
WIDTH = 3
ABBREVIATION_RE = re.compile(r"^[\w-]+$")
# The code ends up inside the reference and in file names.
CODE_RE = re.compile(r"^[\w.-]+$")
MAX_SKIPS = 10_000


def project_code(project: Project) -> str:
    code = project.code.strip()
    if not code:
        raise ValueError(
            f"Project '{project.name}' needs a project code: the reference number "
            f"is {PREFIX}/<project code>/<number>. Set it under Clients and projects."
        )
    if not CODE_RE.match(code):
        raise ValueError(
            f"The project code '{code}' may use only letters, digits, - _ and . "
            "(it becomes part of the reference number)."
        )
    return code


def format_ref(code: str, sequence: int) -> str:
    ref = f"{PREFIX}/{code}/{str(sequence).zfill(WIDTH)}"
    if len(ref) > MAX_PART:  # archive file names are cut at this length
        raise ValueError(
            f"The reference {ref} would be longer than {MAX_PART} characters."
        )
    return ref


def example() -> str:
    return format_ref("R18", 11)


def _taken(session: Session, ref: str) -> bool:
    """Refs must be unique ignoring case, because Windows file names are."""
    return (
        session.scalar(
            select(Document.id).where(func.lower(Document.ref) == ref.lower())
        )
        is not None
    )


def suggest_ref(session: Session, project: Project) -> str:
    """The ref the project's next message would get. Nothing is reserved."""
    code = project_code(project)
    last = (
        session.scalar(
            select(ProjectRefSequence.last_value).where(
                ProjectRefSequence.project_id == project.id
            )
        )
        or 0
    )
    for sequence in range(last + 1, last + 1 + MAX_SKIPS):
        ref = format_ref(code, sequence)
        if not _taken(session, ref):
            return ref
    raise ValueError("No free reference number was found for this project.")


def reserve_ref(session: Session, project: Project) -> str:
    """Take the project's next free ref. Each number is taken with a single
    UPDATE, so two callers never get the same one, and a number whose ref
    already exists (e.g. two projects sharing a code) is skipped. The caller
    must commit; a reserved ref is never handed out again."""
    code = project_code(project)
    session.execute(
        insert(ProjectRefSequence)
        .values(project_id=project.id, last_value=0)
        .on_conflict_do_nothing()
    )
    for _ in range(MAX_SKIPS):
        sequence = session.execute(
            update(ProjectRefSequence)
            .where(ProjectRefSequence.project_id == project.id)
            .values(last_value=ProjectRefSequence.last_value + 1)
            .returning(ProjectRefSequence.last_value)
        ).scalar_one()
        ref = format_ref(code, sequence)
        if not _taken(session, ref):
            return ref
    raise ValueError("No free reference number was found for this project.")
