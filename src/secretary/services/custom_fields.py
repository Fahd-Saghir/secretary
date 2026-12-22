"""Admin-defined custom fields and value validation."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from secretary.db.models import CustomFieldDef, Project

FIELD_TYPES = ("text", "long_text", "number", "date", "dropdown")
SCOPES = ("project", "message_type")
_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_NUMBER_RE = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")
_THOUSANDS_RE = re.compile(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?")

# Placeholder names the program fills itself; custom message fields can't reuse them.
RESERVED_KEYS = frozenset(
    {
        "client",
        "project",
        "authority",
        "contact",
        "contacts",
        "recipient",
        "date",
        "date_long",
        "date_iso",
        "ref",
        "subject",
        "body",
        "official",  # True when the letter carries the stamp
    }
)


# Words that mean something to the template engine; as a placeholder name they
# would silently render the wrong thing (e.g. {{ none }} prints "None").
TEMPLATE_KEYWORDS = frozenset(
    {
        "true", "false", "none", "if", "elif", "else", "endif", "for", "endfor",
        "in", "not", "and", "or", "is", "loop", "range", "set", "with", "macro",
        "call", "filter", "block", "extends", "include", "import", "from", "as",
        "do", "self", "caller", "dict", "lipsum", "cycler", "joiner", "namespace",
    }
)  # fmt: skip


# Built-in project attributes available as project.<name> in templates.
# Project fields live in a dict, so its method names (items, values, get, ...)
# would print "<built-in method ...>" in a letter instead of the value.
PROJECT_RESERVED_KEYS = frozenset({"name", "code", "notes"} | set(dir(dict)))


def make_key(label: str) -> str:
    """Turn a label like 'PO Number' into a placeholder key 'po_number'.
    Returns "" when nothing usable is left (e.g. an Arabic-only label)."""
    key = re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")
    return f"f_{key}" if key and not key[0].isalpha() else key


def list_definitions(
    session: Session, scope: str, owner_id: int = 0
) -> list[CustomFieldDef]:
    return list(
        session.scalars(
            select(CustomFieldDef)
            .where(CustomFieldDef.scope == scope, CustomFieldDef.owner_id == owner_id)
            .order_by(CustomFieldDef.position, CustomFieldDef.id)
        )
    )


def create_definition(
    session: Session,
    scope: str,
    label: str,
    field_type: str,
    required: bool = False,
    default: str = "",
    options: list[str] | None = None,
    key: str = "",
    owner_id: int = 0,
) -> CustomFieldDef:
    if scope not in SCOPES:
        raise ValueError(f"Unknown scope '{scope}'.")
    label = label.strip()
    if not label:
        raise ValueError("Label is required.")
    if field_type not in FIELD_TYPES:
        raise ValueError(f"Field type must be one of {', '.join(FIELD_TYPES)}.")
    key = (key or make_key(label)).strip()
    if not key:
        key = _free_key(session, scope, owner_id)  # e.g. a label with no a-z letters
    if not _KEY_RE.match(key):
        raise ValueError(
            "Key must start with a letter and use only a-z, 0-9 and underscores."
        )
    reserved = {
        "message_type": RESERVED_KEYS,
        "project": PROJECT_RESERVED_KEYS,
    }[scope]
    # Only message-type fields are used as bare names ({{ key }}); project
    # fields are reached as project.<key>, where keywords are harmless.
    if key in reserved or (scope == "message_type" and key in TEMPLATE_KEYWORDS):
        raise ValueError(
            f"'{key}' is filled in by the program; choose a different label or key."
        )
    if session.scalar(
        select(CustomFieldDef).where(
            CustomFieldDef.scope == scope,
            CustomFieldDef.owner_id == owner_id,
            CustomFieldDef.key == key,
        )
    ):
        raise ValueError(f"A field with key '{key}' already exists.")
    options = [o.strip() for o in (options or []) if o.strip()]
    if field_type == "dropdown" and not options:
        raise ValueError("A dropdown needs at least one option.")
    existing = list_definitions(session, scope, owner_id)
    definition = CustomFieldDef(
        scope=scope,
        owner_id=owner_id,
        key=key,
        label=label,
        field_type=field_type,
        required=required,
        options=options if field_type == "dropdown" else [],
        position=max((d.position for d in existing), default=-1) + 1,
    )
    # A default must itself be a valid value for the field.
    definition.default = (
        normalize_value(definition, default) if (default or "").strip() else ""
    )
    session.add(definition)
    session.flush()
    return definition


def _free_key(session: Session, scope: str, owner_id: int) -> str:
    taken = {d.key for d in list_definitions(session, scope, owner_id)}
    return next(
        k
        for k in ("field", *(f"field_{n}" for n in range(2, 10_000)))
        if k not in taken
    )


def delete_definition(session: Session, definition: CustomFieldDef) -> None:
    """Delete a field. For project fields the stored values are removed too, so
    re-adding the same key later cannot bring back stale data."""
    if definition.scope == "project":
        for project in session.scalars(select(Project)):
            if definition.key in project.custom_values:
                project.custom_values = {
                    k: v
                    for k, v in project.custom_values.items()
                    if k != definition.key
                }
    session.delete(definition)
    session.flush()


def move_definition(
    session: Session, definition: CustomFieldDef, direction: int
) -> None:
    """Swap with the neighbour above (-1) or below (+1)."""
    ordered = list_definitions(session, definition.scope, definition.owner_id)
    for i, item in enumerate(ordered):
        item.position = i
    index = ordered.index(definition)
    target = index + direction
    if 0 <= target < len(ordered):
        ordered[index].position, ordered[target].position = target, index
    session.flush()


def parse_number(raw, label: str) -> str:
    """A number as exact decimal text. Accepts 1,500.25; rejects 1,5, NaN,
    1e400 and 1_000."""
    text = str(raw).strip()
    if _THOUSANDS_RE.fullmatch(text):
        text = text.replace(",", "")
    if not _NUMBER_RE.fullmatch(text):
        raise ValueError(f"{label} must be a number.")
    return str(Decimal(text))


def parse_date(raw, label: str) -> str:
    """A date (or ISO text) as ISO text."""
    if isinstance(raw, dt.datetime):
        return raw.date().isoformat()
    if isinstance(raw, dt.date):
        return raw.isoformat()
    try:
        return dt.date.fromisoformat(str(raw).strip()).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be a valid date.") from None


def normalize_value(definition: CustomFieldDef, raw) -> str:
    """Validate a raw value and return its stored (string) form.

    Raises ValueError with a user-friendly message. Empty is allowed unless
    the field is required.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if definition.required:
            raise ValueError(f"{definition.label} is required.")
        return ""
    if definition.field_type == "number":
        return parse_number(raw, definition.label)
    if definition.field_type == "date":
        return parse_date(raw, definition.label)
    if definition.field_type == "dropdown":
        if raw not in definition.options:
            raise ValueError(f"{definition.label}: choose one of the listed options.")
        return str(raw)
    return str(raw).strip()


def normalize_values(definitions: list[CustomFieldDef], raw: dict) -> dict:
    return {d.key: normalize_value(d, raw.get(d.key)) for d in definitions}
