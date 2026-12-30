"""The short note in the email body. The full text is only in the attached PDF."""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict

from secretary.db.models import Authority, Contact, Project
from secretary.db.session import data_dir
from secretary.services import documents, variables

DEFAULTS = {
    "en": (
        "Dear {{ contact.name or contact.title }},\n\n"
        "Please find attached letter {{ ref }} regarding {{ project.name }}."
    ),
    "ar": (
        "السيد / {{ contact.name or contact.title }} المحترم،\n\n"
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


def _sample_context(language: str) -> dict:
    return documents.build_context(
        Project(
            name="Sample Project",
            code="SP-01",
            notes="",
            client_name="Sample Client Co.",
            custom_values={},
        ),
        [Contact(title="Plan Drawer", name="Sam Carter", email="sam@example.com")],
        dt.date.today(),
        "SRM/SP-01/001",
        "",
        "",
        {},
        language,
        authority=Authority(name="Sample Authority", address="PO Box 1\nSample City"),
    )


def save_cover_note(language: str, text: str) -> None:
    """Empty text restores the default. Bad placeholders are rejected, including
    a misspelt part such as {{ contact.nam }}."""
    text = text.strip()
    if text:
        allowed = variables.allowed_names("note", invoice=False)
        unknown = documents.text_variables(text) - allowed
        if unknown:
            raise ValueError("Unknown placeholders: " + ", ".join(sorted(unknown)))
        context = _sample_context(language)
        # project fields differ per installation, so any of them is accepted
        context["project"] = defaultdict(str, context["project"])
        documents.render_text(text, context)
    saved = _saved()
    if text:
        saved[language] = text
    else:
        saved.pop(language, None)
    _path().parent.mkdir(parents=True, exist_ok=True)
    _path().write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")


def render_cover_note(language: str, context: dict) -> str:
    return documents.render_text(get_cover_note(language), context).strip()
