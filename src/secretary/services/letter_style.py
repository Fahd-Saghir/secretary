"""How letters look: paper, margins, the font, size and line spacing of the letter
text, and a stamp image placed on page 1.

Every page and text value may be empty, which means "use the letter template as
it is". The stamp image is a file in the templates folder, so backups carry it.
Style is baked into a letter when it is made; old letters are never changed."""

from __future__ import annotations

import base64
import io
import math
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from markupsafe import Markup
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.orm import Session

from secretary.db.models import LetterStyle
from secretary.db.session import data_dir
from secretary.services import word_copy

PAPERS = {"A4": (210.0, 297.0), "Letter": (215.9, 279.4)}
# Arial first; Tahoma is the Arabic-capable one (installed on every Windows PC).
FONTS = ("Arial", "Times New Roman", "Calibri", "Tahoma")
# What the HTML route falls back to on a server, so Arabic letters still show.
CSS_FAMILY = {
    "Arial": "'Arial', 'Liberation Sans', 'Noto Sans', 'Noto Sans Arabic', sans-serif",
    "Times New Roman": "'Times New Roman', 'Liberation Serif', 'Noto Serif', "
    "'Noto Naskh Arabic', serif",
    "Calibri": "'Calibri', 'Carlito', 'Noto Sans', 'Noto Sans Arabic', sans-serif",
    "Tahoma": "'Tahoma', 'DejaVu Sans', 'Noto Sans', 'Noto Sans Arabic', sans-serif",
}
STAMP_POSITIONS = (
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
    "centre",
    "custom",
)
MARGIN_RANGE, SIZE_RANGE, SPACING_RANGE = (0, 60), (8, 20), (1.0, 2.0)
ROTATION_RANGE = (-45, 45)
MAX_STAMP_BYTES = 5 * 1024 * 1024
MAX_STAMP_PIXELS = 25_000_000
STAMP_LONG_SIDE_PX = 2000  # more is invisible at letter size and bloats every letter
BODY_CLASS = "secretary-body"

_MM_PER_PT = 25.4 / 72
_UNREADABLE = "The stamp must be a PNG or JPG image."
_FIT_TOLERANCE_MM = 0.01
_WEASYPRINT_MARGIN_MM = 75 * 0.75 * _MM_PER_PT  # WeasyPrint's default, 75 px
_FALLBACK_MARGIN_MM = 25.0


@dataclass(frozen=True)
class Style:
    paper: str | None = None
    margin_top_mm: float | None = None
    margin_bottom_mm: float | None = None
    margin_left_mm: float | None = None
    margin_right_mm: float | None = None
    font: str | None = None
    font_size_pt: float | None = None
    line_spacing: float | None = None
    stamp_png: bytes | None = None  # normalised image; None = no app stamp
    stamp_position: str = "bottom-right"
    stamp_x_mm: float = 0.0
    stamp_y_mm: float = 0.0
    stamp_width_mm: float = 40.0
    stamp_rotation: float = 0.0

    def margins_mm(self) -> dict[str, float]:
        """The margins that are set, by side."""
        sides = {
            "top": self.margin_top_mm,
            "bottom": self.margin_bottom_mm,
            "left": self.margin_left_mm,
            "right": self.margin_right_mm,
        }
        return {side: v for side, v in sides.items() if v is not None}

    @property
    def changes_page(self) -> bool:
        return self.paper is not None or bool(self.margins_mm())

    @property
    def changes_text(self) -> bool:
        return any(
            v is not None for v in (self.font, self.font_size_pt, self.line_spacing)
        )


NO_STYLE = Style()


@dataclass(frozen=True)
class Page:
    """Paper and margins in millimetres."""

    width: float
    height: float
    top: float
    right: float
    bottom: float
    left: float


@dataclass(frozen=True)
class PlacedStamp:
    """The (rotated) stamp image and its box, in millimetres from the page's
    top-left corner."""

    png: bytes
    x: float
    y: float
    width: float
    height: float


# ---- the stamp file ----------------------------------------------------------------


def stamp_path(language: str) -> Path:
    return data_dir() / "templates" / f"stamp_{language}.png"


def has_app_stamp(language: str) -> bool:
    return stamp_path(language).exists()


def _open_image(content: bytes) -> Image.Image:
    """The loaded image, or ValueError when `content` is not a readable PNG/JPG."""
    try:
        image = Image.open(io.BytesIO(content))
        image.load()
    except Image.DecompressionBombError:
        raise ValueError("The stamp image has too many pixels.") from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise ValueError(_UNREADABLE) from None
    return image


def normalise_stamp(content: bytes) -> bytes:
    """An uploaded stamp as a clean PNG (upright, with transparency, at most
    2000 px). Raises ValueError, and changes nothing, for anything else."""
    if len(content) > MAX_STAMP_BYTES:
        raise ValueError("The stamp image is too large (the limit is 5 MB).")
    try:
        header = Image.open(io.BytesIO(content))
    except Image.DecompressionBombError:
        raise ValueError("The stamp image has too many pixels.") from None
    except (UnidentifiedImageError, OSError, ValueError):
        raise ValueError(_UNREADABLE) from None
    if header.format not in ("PNG", "JPEG"):
        raise ValueError(_UNREADABLE)
    if header.width * header.height > MAX_STAMP_PIXELS:
        raise ValueError("The stamp image has too many pixels.")
    image = ImageOps.exif_transpose(_open_image(content)).convert("RGBA")
    image.thumbnail((STAMP_LONG_SIDE_PX, STAMP_LONG_SIDE_PX))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


# ---- checking ----------------------------------------------------------------------


def _check_range(value: float | None, label: str, low: float, high: float, unit: str):
    if value is not None and not low <= value <= high:
        raise ValueError(f"{label} must be between {low:g} and {high:g}{unit}.")


def validate(style: Style) -> None:
    """Raises ValueError, naming the field and its range, for a bad value. Whether
    the stamp fits on the page is checked separately, because it needs the page."""
    if style.paper is not None and style.paper not in PAPERS:
        raise ValueError("Paper must be A4 or Letter.")
    if style.font is not None and style.font not in FONTS:
        raise ValueError("Choose one of the listed fonts.")
    for label, value in (
        ("Top margin", style.margin_top_mm),
        ("Bottom margin", style.margin_bottom_mm),
        ("Left margin", style.margin_left_mm),
        ("Right margin", style.margin_right_mm),
    ):
        _check_range(value, label, *MARGIN_RANGE, " mm")
    _check_range(style.font_size_pt, "Font size", *SIZE_RANGE, " pt")
    _check_range(style.line_spacing, "Line spacing", *SPACING_RANGE, "")
    if style.stamp_position not in STAMP_POSITIONS:
        raise ValueError("Choose a stamp position from the list.")
    if not math.isfinite(style.stamp_x_mm) or not math.isfinite(style.stamp_y_mm):
        raise ValueError("The stamp offsets must be numbers.")
    if not style.stamp_width_mm > 0:
        raise ValueError("The stamp width must be more than 0 mm.")
    _check_range(style.stamp_rotation, "Rotation", *ROTATION_RANGE, " degrees")


# ---- the page and where the stamp goes --------------------------------------------


def _mm(length, default: float) -> float:
    return length.mm if length is not None else default


def _docx_page(document) -> Page:
    section = document.sections[0]
    return Page(
        _mm(section.page_width, 210.0),
        _mm(section.page_height, 297.0),
        _mm(section.top_margin, _FALLBACK_MARGIN_MM),
        _mm(section.right_margin, _FALLBACK_MARGIN_MM),
        _mm(section.bottom_margin, _FALLBACK_MARGIN_MM),
        _mm(section.left_margin, _FALLBACK_MARGIN_MM),
    )


def _html_page(source: str) -> Page:
    size, margins = word_copy.html_page_box(source)
    width, height = size or PAPERS["A4"]

    def side(name: str) -> float:
        return margins[name] * _MM_PER_PT if name in margins else _WEASYPRINT_MARGIN_MM

    return Page(width, height, side("top"), side("right"), side("bottom"), side("left"))


def _with_style(page: Page, style: Style) -> Page:
    """The page after the style's own values win over the template's."""
    width, height = page.width, page.height
    if style.paper:
        width, height = PAPERS[style.paper]
        if page.width > page.height:  # a landscape letter stays landscape
            width, height = height, width

    def pick(new: float | None, old: float) -> float:
        return old if new is None else new

    return Page(
        width,
        height,
        pick(style.margin_top_mm, page.top),
        pick(style.margin_right_mm, page.right),
        pick(style.margin_bottom_mm, page.bottom),
        pick(style.margin_left_mm, page.left),
    )


def page_of_template(template_path: Path, style: Style) -> Page:
    """The page a letter made from this template and style gets."""
    if not template_path.exists():
        page = Page(*PAPERS["A4"], *(_FALLBACK_MARGIN_MM,) * 4)
    elif word_copy.is_html(template_path):
        try:
            page = _html_page(template_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError) as e:
            raise ValueError(f"The HTML file could not be read: {e}") from None
    else:
        try:
            page = _docx_page(Document(str(template_path)))
        except PackageNotFoundError:
            raise ValueError("The Word letter template cannot be read.") from None
    return _with_style(page, style)


def place_stamp(style: Style, page: Page) -> PlacedStamp:
    """Rotate the stamp, size it and place it. Raises ValueError when any part
    would fall outside the page."""
    image = _open_image(style.stamp_png).convert("RGBA")
    scale = style.stamp_width_mm / image.width
    turned = image.rotate(
        -style.stamp_rotation, expand=True, resample=Image.Resampling.BICUBIC
    )  # a positive angle turns clockwise, as in Word
    width, height = turned.width * scale, turned.height * scale
    x, y = _origin(style, page, width, height)
    if (
        x < -_FIT_TOLERANCE_MM
        or y < -_FIT_TOLERANCE_MM
        or x + width > page.width + _FIT_TOLERANCE_MM
        or y + height > page.height + _FIT_TOLERANCE_MM
    ):
        raise ValueError(
            f"The stamp would fall outside the page (the page is {page.width:g} x "
            f"{page.height:g} mm; the stamp would reach {x + width:.0f} x "
            f"{y + height:.0f} mm). Make it smaller or move it."
        )
    out = io.BytesIO()
    turned.save(out, "PNG")
    return PlacedStamp(out.getvalue(), x, y, width, height)


def _origin(style: Style, page: Page, width: float, height: float):
    """Top-left corner of the stamp. Presets sit inside the margins and are moved
    by the offsets; `custom` is exactly the offsets from the page corner."""
    if style.stamp_position == "custom":
        return style.stamp_x_mm, style.stamp_y_mm
    area_w = page.width - page.left - page.right
    area_h = page.height - page.top - page.bottom
    horizontal, vertical = {
        "top-left": ("left", "top"),
        "top-right": ("right", "top"),
        "bottom-left": ("left", "bottom"),
        "bottom-right": ("right", "bottom"),
        "centre": ("centre", "centre"),
    }[style.stamp_position]
    x = {
        "left": page.left,
        "right": page.left + area_w - width,
        "centre": page.left + (area_w - width) / 2,
    }[horizontal]
    y = {
        "top": page.top,
        "bottom": page.top + area_h - height,
        "centre": page.top + (area_h - height) / 2,
    }[vertical]
    return x + style.stamp_x_mm, y + style.stamp_y_mm


# ---- saved style -------------------------------------------------------------------

_COLUMNS = (
    "paper",
    "margin_top_mm",
    "margin_bottom_mm",
    "margin_left_mm",
    "margin_right_mm",
    "font",
    "font_size_pt",
    "line_spacing",
    "stamp_position",
    "stamp_x_mm",
    "stamp_y_mm",
    "stamp_width_mm",
    "stamp_rotation",
)
_PAGE_AND_TEXT_COLUMNS = _COLUMNS[:8]  # everything before the stamp's own settings


def load_style(session: Session, language: str) -> Style:
    """The saved style (the defaults when none) with the stamp image, if any.
    Raises ValueError when the stamp file cannot be read: an official letter must
    never lose its stamp without anyone noticing."""
    row = session.get(LetterStyle, language)
    values = {c: getattr(row, c) for c in _COLUMNS} if row else {}
    path = stamp_path(language)
    if path.exists():
        content = path.read_bytes()
        try:
            _open_image(content)
        except ValueError:
            raise ValueError(
                f"The stamp image for '{language}' cannot be read; upload it again "
                "or remove it in Settings > Letter style."
            ) from None
        values["stamp_png"] = content
    return Style(**values)


def save_style(
    session: Session, language: str, style: Style, template_path: Path
) -> None:
    """Check and store the style. A stamp that would fall outside the page is
    refused. The image file is written last, after everything else is checked."""
    validate(style)
    if style.stamp_png is not None:
        place_stamp(style, page_of_template(template_path, style))
    row = session.get(LetterStyle, language)
    if row is None:
        row = LetterStyle(language=language)
        session.add(row)
    for column in _COLUMNS:
        setattr(row, column, getattr(style, column))
    session.flush()
    if style.stamp_png is not None:
        _write_stamp(language, style.stamp_png)


def _write_stamp(language: str, content: bytes) -> None:
    target = stamp_path(language)
    if target.exists() and target.read_bytes() == content:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, staged_name = tempfile.mkstemp(dir=target.parent, suffix=".new")
    staged = Path(staged_name)
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(content)
        try:
            os.replace(staged, target)
        except OSError:
            raise ValueError("The stamp file is in use; try again.") from None
    finally:
        staged.unlink(missing_ok=True)


def reset_style(session: Session, language: str) -> None:
    """Back to the template's own paper, margins, font, size and spacing. The
    stamp and where it goes are kept."""
    row = session.get(LetterStyle, language)
    if row is not None:
        for column in _PAGE_AND_TEXT_COLUMNS:
            setattr(row, column, None)
        session.flush()


def remove_stamp(language: str) -> None:
    """Delete the stamp image; letters then come out as the template makes them."""
    try:
        stamp_path(language).unlink(missing_ok=True)
    except OSError:
        raise ValueError("The stamp file is in use; try again.") from None


# ---- applying it to a Word letter ------------------------------------------------


def apply_docx_page(document, style: Style) -> None:
    """Paper and margins of a python-docx document, where the style sets them."""
    if not style.changes_page:
        return
    size = None
    if style.paper:
        width, height = PAPERS[style.paper]
        page = _docx_page(document)
        size = (height, width) if page.width > page.height else (width, height)
    word_copy.set_page(document, size, style.margins_mm())


def add_docx_stamp(docx_path: Path, style: Style, official: bool) -> None:
    """Float the stamp over page 1 of a filled Word letter (official only)."""
    if not official or style.stamp_png is None:
        return
    document = Document(str(docx_path))
    placed = place_stamp(style, _docx_page(document))
    first = (document.paragraphs or [document.add_paragraph()])[0]
    word_copy.add_floating_picture(
        first, placed.png, placed.x, placed.y, placed.width, placed.height
    )
    document.save(str(docx_path))


# ---- applying it to an HTML letter -----------------------------------------------


def html_body_css(style: Style) -> str:
    """Font, size and spacing of the letter text, as inline CSS."""
    parts = []
    if style.font:
        parts.append(f"font-family:{CSS_FAMILY[style.font]}")
    if style.font_size_pt:
        parts.append(f"font-size:{style.font_size_pt:g}pt")
    if style.line_spacing:
        parts.append(f"line-height:{style.line_spacing:g}")
    return ";".join(parts)


def wrap_html_body(body, style: Style, edited: bool):
    """The letter text inside a block that carries the style, so only it changes.
    Plain text goes in a span, because a template may put `{{ body }}` inside a
    paragraph. Edited text holds paragraphs and lists, which a span cannot hold
    (a paragraph inside `<p>{{ body }}</p>` would close it), so it gets a div."""
    tag = "div" if edited else "span"
    display = "" if edited else "display:block;"
    return (
        Markup(f'<{tag} class="{BODY_CLASS}" style="{display}{html_body_css(style)}">')
        + body
        + Markup(f"</{tag}>")
    )


def _text_css(style: Style) -> str:
    """The same font, size and spacing as a rule, so they also win over a template
    rule like `p { font-size: 10pt }`. Inline sizes of edited text still win."""
    selector = ", ".join(
        f".{BODY_CLASS} {tag}".strip() for tag in ("", "p", "li", "div")
    )
    return f"<style>{selector} {{ {html_body_css(style)} }}</style>"


def _page_css(style: Style, page: Page) -> str:
    rules = []
    if style.paper:
        rules.append(f"size: {page.width:g}mm {page.height:g}mm !important;")
    for side, value in style.margins_mm().items():
        rules.append(f"margin-{side}: {value:g}mm !important;")
    return "<style>@page { " + " ".join(rules) + " }</style>"


def _stamp_tag(placed: PlacedStamp, page: Page) -> str:
    data = base64.b64encode(placed.png).decode("ascii")
    return (
        f'<img id="{word_copy.STAMP_ID}" alt="" src="data:image/png;base64,{data}" '
        f'data-x-mm="{placed.x:.2f}" data-y-mm="{placed.y:.2f}" '
        f'data-w-mm="{placed.width:.2f}" data-h-mm="{placed.height:.2f}" '
        f'style="position:absolute;left:{placed.x - page.left:.2f}mm;'
        f"top:{placed.y - page.top:.2f}mm;width:{placed.width:.2f}mm;"
        f'height:{placed.height:.2f}mm;margin:0;border:0;z-index:1000">'
    )


def style_html(html: str, style: Style, official: bool) -> str:
    """The filled HTML letter with the style's page and text rules and, for an
    official letter, the stamp. The stamp is out of the text flow, so no text moves."""
    stamped = official and style.stamp_png is not None
    if style.changes_text:
        html = _insert_before(html, "</head>", _text_css(style))
    if not style.changes_page and not stamped:
        return html
    page = _with_style(_html_page(html), style)
    if stamped:
        tag = _stamp_tag(place_stamp(style, page), page)
        html = _insert_after(html, r"<body\b[^>]*>", tag)
    if style.changes_page:
        html = _insert_before(html, "</head>", _page_css(style, page))
    return html


def _insert_after(html: str, pattern: str, text: str) -> str:
    if m := re.search(pattern, html, re.IGNORECASE):
        return html[: m.end()] + text + html[m.end() :]
    return text + html


def _insert_before(html: str, marker: str, text: str) -> str:
    if m := re.search(re.escape(marker), html, re.IGNORECASE):
        return html[: m.start()] + text + html[m.start() :]
    return text + html
