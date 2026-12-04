"""The short note in the email body. The full text is only in the attached PDF."""

from __future__ import annotations

import json

from secretary.db.session import data_dir
from secretary.services import custom_fields, documents

DEFAULTS = {
    "en": (
        "Dear {{ contact.name }},\n\n"
        "Please find attached letter {{ ref }} regarding {{ project.name }}."
    ),
    "ar": (
        "السيد / {{ contact.name }} المحترم،\n\n"
        "تحية طيبة وبعد،\n"
        "نرفق لكم الكتاب رقم {{ ref }} بخصوص المشروع {{ project.name }}.\n\n"
        "وتفضلوا بقبول فائق الاحترام والتقدير."
    ),
}


def _path():
    return data_dir() / "cover_notes.json"


def _saved() -> dict[str, str]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def get_cover_note(language: str) -> str:
    note = _saved().get(language)
    return (
        note if isinstance(note, str) and note.strip() else DEFAULTS.get(language, "")
    )


def save_cover_note(language: str, text: str) -> None:
    """Empty text restores the default. Bad placeholders are rejected."""
    text = text.strip()
    if text:
        unknown = documents.text_variables(text) - custom_fields.RESERVED_KEYS
        if unknown:
            raise ValueError("Unknown placeholders: " + ", ".join(sorted(unknown)))
    saved = _saved()
    if text:
        saved[language] = text
    else:
        saved.pop(language, None)
    _path().parent.mkdir(parents=True, exist_ok=True)
    _path().write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")


def render_cover_note(language: str, context: dict) -> str:
    return documents.render_text(get_cover_note(language), context).strip()
