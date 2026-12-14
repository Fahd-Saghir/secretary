"""The letter text editor: a rich-text box shown on the page.

The box itself is the small web page in `editor_frontend/`. It returns the HTML
the user has typed once they pause or leave the box, and `None` until then.
That text is never trusted: `services.rich_text` cleans it again before use.
"""

from __future__ import annotations

from pathlib import Path

import streamlit.components.v1 as components

_editor = components.declare_component(
    "secretary_letter_editor", path=str(Path(__file__).parent / "editor_frontend")
)


def letter_editor(
    html: str, *, key: str, token: str, rtl: bool = False, height: int = 420
) -> str | None:
    """Show `html` for editing. The box starts again from `html` whenever `token`
    changes (a different subject, language or letter). Returns the edited HTML, or
    None while the user has not changed anything."""
    return _editor(html=html, token=token, dir="rtl" if rtl else "ltr",
                   height=height, key=key, default=None)  # fmt: skip
