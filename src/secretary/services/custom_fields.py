"""Admin-defined custom fields and value validation."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from secretary.db.models import CustomFieldDef

FIELD_TYPES = ("text", "long_text", "number", "date", "dropdown")
SCOPES = ("project", "message_type")
_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")

# Placeholder names the program fills itself; custom message fields can't reuse them.
RESERVED_KEYS = frozenset(
    {
        "client",
        "project",
        "contact",
        "contacts",
        "date",
        "date_long",
        "date_iso",
        "ref",
        "subject",
        "body",
    }
)


# Built-in project attributes available as project.<name> in templates.
PROJECT_RESERVED_KEYS = frozenset({"name", "code", "notes"})


def make_key(label: str) -> str:
    """Turn a label like 'PO Number' into a placeholder key 'po_number'."""
    key = re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")
    if not key or not key[0].isalpha():
        key = f"f_{key}" if key else ""
    return key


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
    if not _KEY_RE.match(key):
        raise ValueError(
            "Key must start with a letter and use only a-z, 0-9 and underscores."
        )
    reserved = {
        "message_type": RESERVED_KEYS,
        "project": PROJECT_RESERVED_KEYS,
    }[scope]
    if key in reserved:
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
    count = len(list_definitions(session, scope, owner_id))
    definition = CustomFieldDef(
        scope=scope,
        owner_id=owner_id,
        key=key,
        label=label,
        field_type=field_type,
        required=required,
        default=default,
        options=options if field_type == "dropdown" else [],
        position=count,
    )
    session.add(definition)
    session.flush()
    return definition


def delete_definition(session: Session, definition: CustomFieldDef) -> None:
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
        try:
            return str(Decimal(str(raw).replace(",", "").strip()))
        except InvalidOperation:
            raise ValueError(f"{definition.label} must be a number.") from None
    if definition.field_type == "date":
        if isinstance(raw, dt.date):
            return raw.isoformat()
        try:
            return dt.date.fromisoformat(str(raw).strip()).isoformat()
        except ValueError:
            raise ValueError(f"{definition.label} must be a valid date.") from None
    if definition.field_type == "dropdown":
        if raw not in definition.options:
            raise ValueError(f"{definition.label}: choose one of the listed options.")
        return str(raw)
    return str(raw).strip()


def normalize_values(definitions: list[CustomFieldDef], raw: dict) -> dict:
    return {d.key: normalize_value(d, raw.get(d.key)) for d in definitions}
