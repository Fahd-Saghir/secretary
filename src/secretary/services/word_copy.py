"""An editable Word copy of a letter, made without Word.

On a server the letters are HTML files turned into PDFs. Staff sometimes want to
change a letter by hand first, so this builds a .docx from the same filled-in
HTML: the text, bold and size, the right-to-left direction for Arabic, side by
side header blocks (as a table), embedded pictures (logo, stamp) and the page
footer. It follows the letter structure used here (paragraphs, divs, line
breaks, tables, images), not every corner of HTML and CSS, so the layout can
differ slightly from the PDF. Only pictures embedded in the file are used:
nothing is ever fetched from the network.
"""

from __future__ import annotations

import base64
import binascii
import copy
import io
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document as new_document
from docx import Document as open_document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Emu, Mm, Pt, RGBColor
from docx.text.paragraph import Paragraph
from lxml import etree
from lxml import html as lxml_html

HTML_SUFFIXES = (".html", ".htm")

_BLOCK = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "blockquote",
    "pre", "section", "article", "header", "footer", "center", "address", "body",
}  # fmt: skip
_SKIP = {"head", "style", "script", "title", "meta", "link", "noscript"}
_HEADING_PT = {"h1": 20, "h2": 16, "h3": 14, "h4": 12, "h5": 11, "h6": 10}
_INHERITED = (
    "font-weight", "font-style", "text-decoration", "font-size", "font-family",
    "direction", "text-align", "line-height", "color",
)  # fmt: skip
_ARABIC = re.compile(r"[֐-ࣿיִ-﷿ﹰ-﻿]")
_DEFAULT_PT = 11.0

# the order Word wants child elements in (it rejects files that break it)
_PPR = ("w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
        "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
        "w:textDirection", "w:textAlignment", "w:textboxTightWrap", "w:outlineLvl",
        "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")  # fmt: skip
_RPR = ("w:rStyle", "w:rFonts", "w:b", "w:bCs", "w:i", "w:iCs", "w:caps",
        "w:smallCaps", "w:strike", "w:dstrike", "w:outline", "w:shadow", "w:emboss",
        "w:imprint", "w:noProof", "w:snapToGrid", "w:vanish", "w:webHidden",
        "w:color", "w:spacing", "w:w", "w:kern", "w:position", "w:sz", "w:szCs",
        "w:highlight", "w:u", "w:effect", "w:bdr", "w:shd", "w:fitText",
        "w:vertAlign", "w:rtl", "w:cs", "w:em", "w:lang")  # fmt: skip
_TBLPR = ("w:tblStyle", "w:tblpPr", "w:tblOverlap", "w:bidiVisual",
          "w:tblStyleRowBandSize", "w:tblStyleColBandSize", "w:tblW", "w:jc",
          "w:tblCellSpacing", "w:tblInd", "w:tblBorders", "w:shd", "w:tblLayout",
          "w:tblCellMar", "w:tblLook")  # fmt: skip


def is_html(path: Path | str) -> bool:
    return Path(path).suffix.lower() in HTML_SUFFIXES


STAMP_ID = "secretary-stamp"


def _picture_bytes(src: str) -> bytes | None:
    """The bytes of a picture embedded as a data: address, else None."""
    m = re.fullmatch(r"data:image/[\w.+-]+;base64,(.*)", src.strip(), re.DOTALL)
    if not m:
        return None
    try:
        return base64.b64decode(re.sub(r"\s+", "", m.group(1)), validate=True)
    except (binascii.Error, ValueError):
        return None


def make_word_copy(source: Path | str, out_path: Path | str) -> Path:
    """A .docx of the letter at `source`: Word letters are copied, HTML ones
    converted. Raises ValueError when the file cannot be turned into Word."""
    source, out_path = Path(source), Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not is_html(source):
        shutil.copyfile(source, out_path)
        return out_path
    try:
        text = source.read_text(encoding="utf-8")
        html_to_docx(text, out_path)
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001 - a bad file must not crash the page
        raise ValueError(f"The Word copy could not be made: {e}") from None
    return out_path


# ---- small CSS ---------------------------------------------------------------


def _insert(parent, child, order: tuple[str, ...]) -> None:
    """Add `child` to `parent` in the position the schema requires."""
    tag = child.tag
    names = [qn(n) for n in order]
    for existing in parent.findall(tag):
        parent.remove(existing)
    later = [n for n in order[names.index(tag) + 1 :]]
    parent.insert_element_before(child, *later)


def _length(value: str | None, font_pt: float = _DEFAULT_PT) -> float | None:
    """A CSS length in points, or None when it is missing or unsupported."""
    if not value:
        return None
    m = re.fullmatch(r"\s*(-?[\d.]+)\s*(pt|px|cm|mm|in|em|rem)?\s*", value)
    if not m:
        return None
    number, unit = float(m.group(1)), m.group(2)
    if unit in (None, "px"):
        return number * 0.75
    return (
        number
        * {
            "pt": 1,
            "cm": 28.3465,
            "mm": 2.83465,
            "in": 72,
            "em": font_pt,
            "rem": _DEFAULT_PT,
        }[unit]
    )


def _box(value: str, font_pt: float) -> tuple[float, float, float, float]:
    """The `margin` shorthand as (top, right, bottom, left) points."""
    parts = [_length(p, font_pt) or 0.0 for p in value.split()[:4]]
    if not parts:
        return 0.0, 0.0, 0.0, 0.0
    if len(parts) == 1:
        parts *= 4
    elif len(parts) == 2:
        parts = [parts[0], parts[1], parts[0], parts[1]]
    elif len(parts) == 3:
        parts = [parts[0], parts[1], parts[2], parts[1]]
    return parts[0], parts[1], parts[2], parts[3]


def _declarations(text: str) -> dict[str, str]:
    out = {}
    for item in text.split(";"):
        if ":" in item:
            name, _, value = item.partition(":")
            out[name.strip().lower()] = value.strip().removesuffix("!important").strip()
    return out


def _strip_at_rules(css: str) -> tuple[str, str]:
    """(@page rule text, the other rules): at-rules may nest braces."""
    pages, rest, i = [], [], 0
    while i < len(css):
        if css.startswith("@", i):
            start = css.index("{", i) if "{" in css[i:] else len(css)
            depth, j = 0, start
            while j < len(css):
                depth += css[j] == "{"
                depth -= css[j] == "}"
                j += 1
                if depth == 0:
                    break
            if css[i:start].strip().startswith("@page"):
                pages.append(css[start:j])
            i = j
        else:
            rest.append(css[i])
            i += 1
    return "\n".join(pages), "".join(rest)


@dataclass
class _Rule:
    parts: list[tuple[str, frozenset[str]]]  # compound selectors, outermost first
    declarations: dict[str, str]
    weight: int
    order: int

    def matches(self, el) -> bool:
        if not self._compound(self.parts[-1], el):
            return False
        node, i = el.getparent(), len(self.parts) - 2
        while i >= 0 and node is not None:
            if self._compound(self.parts[i], node):
                i -= 1
            node = node.getparent()
        return i < 0

    @staticmethod
    def _compound(part, el) -> bool:
        tag, classes = part
        if tag and tag != el.tag:
            return False
        return classes <= set((el.get("class") or "").split())


def _parse_rules(css: str) -> list[_Rule]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    rules: list[_Rule] = []
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        declarations = _declarations(body)
        for selector in selectors.split(","):
            parts = []
            for compound in selector.split():
                m = re.fullmatch(r"([a-zA-Z][\w-]*|\*)?((?:\.[\w-]+)*)", compound)
                if not m:
                    parts = []
                    break
                tag = m.group(1) if m.group(1) not in (None, "*") else ""
                classes = frozenset(c for c in m.group(2).split(".") if c)
                parts.append((tag.lower(), classes))
            if parts:
                weight = sum(10 * len(c) + (1 if t else 0) for t, c in parts)
                rules.append(_Rule(parts, declarations, weight, len(rules)))
    rules.sort(key=lambda r: (r.weight, r.order))
    return rules


# ---- the document -------------------------------------------------------------


_PAPER_MM = {"a4": (210.0, 297.0), "letter": (215.9, 279.4)}
_SIDES = ("top", "right", "bottom", "left")
_PT_PER_MM = 72 / 25.4


def _paper_size(value: str) -> tuple[float, float] | None:
    """The CSS `size` value (A4, letter, or two lengths) as (width, height) mm."""
    words = value.lower().split()
    landscape = "landscape" in words
    words = [w for w in words if w not in ("landscape", "portrait")]
    if len(words) == 1 and words[0] in _PAPER_MM:
        size = _PAPER_MM[words[0]]
    elif len(words) == 2 and all(_length(w) for w in words):
        size = (_length(words[0]) / _PT_PER_MM, _length(words[1]) / _PT_PER_MM)
    else:
        return None
    return (size[1], size[0]) if landscape else size


def page_box(page_css: str) -> tuple[tuple[float, float] | None, dict[str, float]]:
    """What `@page` text declares: the paper size in mm (None when not given) and
    the margins it gives, by side, in points. Later declarations win."""
    declared = re.sub(r"@[\w-]+\s*\{[^{}]*\}", "", page_css)  # not the margin boxes
    size, margins = None, {}
    for name, value in re.findall(
        r"(?<![\w-])(size|margin(?:-top|-right|-bottom|-left)?)\s*:\s*([^;}]+)",
        declared,
    ):
        value = value.split("!")[0].strip()
        if name == "size":
            size = _paper_size(value) or size
        elif name == "margin":
            margins.update(zip(_SIDES, _box(value, _DEFAULT_PT), strict=True))
        elif (length := _length(value)) is not None:
            margins[name.removeprefix("margin-")] = length
    return size, margins


def html_page_box(source: str) -> tuple[tuple[float, float] | None, dict[str, float]]:
    """`page_box` of the `<style>` text of an HTML letter."""
    try:
        root = lxml_html.document_fromstring(source)
    except (etree.ParserError, ValueError):
        return None, {}
    return page_box(_strip_at_rules(" ".join(root.xpath("//style/text()")))[0])


@dataclass
class _Page:
    size_mm: tuple[float, float] = (210.0, 297.0)
    margins_pt: tuple[float, float, float, float] = (56.0, 56.0, 68.0, 56.0)
    footer: str = ""


def _page_settings(page_css: str) -> _Page:
    page = _Page()
    size, margins = page_box(page_css)
    if size:
        page.size_mm = size
    page.margins_pt = tuple(
        margins.get(side, old)
        for side, old in zip(_SIDES, page.margins_pt, strict=True)
    )
    if m := re.search(
        r"@bottom-center\s*\{[^}]*?content\s*:\s*([\"'])(.*?)\1", page_css, re.DOTALL
    ):
        page.footer = m.group(2)
    return page


@dataclass
class _Style:
    values: dict[str, str] = field(default_factory=dict)

    def get(self, name: str, default: str = "") -> str:
        return self.values.get(name, default)

    @property
    def font_pt(self) -> float:
        return _length(self.get("font-size"), _DEFAULT_PT) or _DEFAULT_PT

    @property
    def bold(self) -> bool:
        weight = self.get("font-weight")
        return weight in ("bold", "bolder") or (weight.isdigit() and int(weight) >= 600)

    @property
    def rtl(self) -> bool:
        return self.get("direction") == "rtl"


class _Converter:
    def __init__(self, root) -> None:
        self.root = root
        styles = " ".join(root.xpath("//style/text()"))
        page_css, other = _strip_at_rules(styles)
        self.page = _page_settings(page_css)
        self.rules = _parse_rules(other)
        self._cache: dict[int, _Style] = {}
        self.stamp = None  # the <img id="secretary-stamp"> of a stamped letter
        body = root.find("body")
        self.body = body if body is not None else root
        self.doc = new_document()
        self._set_up_document()

    # -- styles --
    def style(self, el) -> _Style:
        key = id(el)
        if key in self._cache:
            return self._cache[key]
        parent = el.getparent()
        values: dict[str, str] = {}
        if parent is not None:
            parent_values = self.style(parent).values
            values.update(
                {k: parent_values[k] for k in _INHERITED if k in parent_values}
            )
        tag = el.tag
        if tag in ("b", "strong") or tag in _HEADING_PT:
            values["font-weight"] = "bold"
        if tag in ("i", "em"):
            values["font-style"] = "italic"
        if tag == "u":
            values["text-decoration"] = "underline"
        if tag in _HEADING_PT:
            values["font-size"] = f"{_HEADING_PT[tag]}pt"
        if tag == "center":
            values["text-align"] = "center"
        if el.get("dir") in ("rtl", "ltr"):
            values["direction"] = el.get("dir")
        if el.get("align") in ("left", "right", "center", "justify"):
            values["text-align"] = el.get("align")
        for rule in self.rules:
            if rule.matches(el):
                values.update(rule.declarations)
        values.update(_declarations(el.get("style") or ""))
        if m := re.fullmatch(r"[\d.]+", values.get("line-height", "")):
            values["line-height"] = m.group(0)
        self._cache[key] = style = _Style(values)
        return style

    # -- set-up --
    def _set_up_document(self) -> None:
        section = self.doc.sections[0]
        section.page_width, section.page_height = (Mm(v) for v in self.page.size_mm)
        top, right, bottom, left = self.page.margins_pt
        section.top_margin, section.bottom_margin = Pt(top), Pt(bottom)
        section.left_margin, section.right_margin = Pt(left), Pt(right)
        section.footer_distance = Cm(1.0)
        self.text_width = (
            section.page_width - section.left_margin - section.right_margin
        )
        base = self.style(self.body)
        normal = self.doc.styles["Normal"]
        normal.font.size = Pt(base.font_pt)
        if name := self._family(base):
            self._font_name(normal.element.get_or_add_rPr(), name)
            normal.font.name = name
        if self.page.footer:
            self._footer(section, base)

    @staticmethod
    def _family(style: _Style) -> str:
        for family in style.get("font-family").split(","):
            family = family.strip().strip("'\"")
            if family and family.lower() not in {
                "sans-serif", "serif", "monospace", "cursive", "fantasy", "system-ui",
            }:  # fmt: skip
                return family
        return ""

    @staticmethod
    def _font_name(rpr, name: str) -> None:
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            _insert(rpr, fonts, _RPR)
        for attribute in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            fonts.set(qn(attribute), name)
        for theme in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
            fonts.attrib.pop(qn(theme), None)  # a theme font would win over the name

    def _footer(self, section, base: _Style) -> None:
        paragraph = section.footer.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = paragraph.add_run(self.page.footer)
        run.font.size = Pt(9)

    # -- walking the HTML --
    def convert(self, out_path: Path) -> None:
        builder = _Builder(self, self.doc, self.text_width)
        builder.visit(self.body)
        builder.finish()
        if self.stamp is not None:
            self._add_stamp(self.stamp)
        self.doc.save(str(out_path))

    def _add_stamp(self, el) -> None:
        """Float the letter's app stamp over page 1, where the HTML puts it."""
        blob = _picture_bytes(el.get("src") or "")
        if blob is None:
            return
        x, y, w, h = (float(el.get(f"data-{n}-mm", 0)) for n in ("x", "y", "w", "h"))
        first = (self.doc.paragraphs or [self.doc.add_paragraph()])[0]
        add_floating_picture(first, blob, x, y, w, h)


class _Builder:
    """Writes blocks of HTML into one container (the page or a table cell)."""

    def __init__(self, converter: _Converter, container, width: int) -> None:
        self.c = converter
        self.container = container
        self.width = width
        self.paragraph = None
        self.unused_first = (
            container.paragraphs[0]
            if hasattr(container, "paragraphs") and container.paragraphs
            else None
        )
        self.blocks: list = []  # elements being walked
        self.space_before = 0.0
        self.space_after = 0.0
        self.line_start = True

    # -- paragraphs --
    def _new_paragraph(self, style: _Style):
        paragraph = self.unused_first or self.container.add_paragraph()
        self.unused_first = None
        fmt = paragraph.paragraph_format
        fmt.space_before = Pt(max(self.space_before, self.space_after))
        fmt.space_after = Pt(0)
        self.space_before = self.space_after = 0.0
        try:
            fmt.line_spacing = float(style.get("line-height")) or None
        except ValueError:
            fmt.line_spacing = None
        if style.rtl:
            _insert(paragraph._p.get_or_add_pPr(), OxmlElement("w:bidi"), _PPR)
        align = style.get("text-align")
        if align in ("left", "right", "center", "justify"):
            self._align(paragraph, align, style.rtl)
        self.paragraph = paragraph
        self.line_start = True
        return paragraph

    @staticmethod
    def _align(paragraph, side: str, rtl: bool) -> None:
        if rtl and side in ("left", "right"):  # in right-to-left text Word swaps them
            side = "left" if side == "right" else "right"
        paragraph.alignment = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        }[side]

    def end_paragraph(self) -> None:
        if self.paragraph is not None and self.paragraph.runs:
            last = self.paragraph.runs[-1]
            if last.text:
                last.text = last.text.rstrip(" ")
        self.paragraph = None

    def _block_style(self, el) -> _Style:
        return self.c.style(self.blocks[-1] if self.blocks else el)

    # -- text --
    def text(self, text: str | None, owner) -> None:
        if not text:
            return
        text = re.sub(r"[ \t\r\n\f]+", " ", text)
        if (
            self.paragraph is None
            or self.line_start
            or self.paragraph.runs
            and self.paragraph.runs[-1].text.endswith(" ")
        ):
            text = text.lstrip(" ")
        if not text:
            return
        style = self.c.style(owner)
        if self.paragraph is None:
            self._new_paragraph(self._block_style(owner))
        run = self.paragraph.add_run(text)
        self.line_start = False
        self._format(run, style, text)

    def _format(self, run, style: _Style, text: str) -> None:
        run.font.bold = True if style.bold else None
        run.font.italic = True if style.get("font-style") == "italic" else None
        if "underline" in style.get("text-decoration"):
            run.font.underline = True
        run.font.size = Pt(style.font_pt)
        if m := re.fullmatch(r"#([0-9a-fA-F]{6})", style.get("color")):
            run.font.color.rgb = RGBColor.from_string(m.group(1).upper())
        if name := self.c._family(style):
            self.c._font_name(run._r.get_or_add_rPr(), name)
        if style.rtl and _ARABIC.search(text):
            rpr = run._r.get_or_add_rPr()
            run.font.rtl = True
            if style.bold:
                _insert(rpr, OxmlElement("w:bCs"), _RPR)
            size = OxmlElement("w:szCs")
            size.set(qn("w:val"), str(int(style.font_pt * 2)))
            _insert(rpr, size, _RPR)

    def line_break(self, owner) -> None:
        if self.paragraph is None:
            self._new_paragraph(self._block_style(owner))
        if (
            not self.paragraph.runs
            and owner.getnext() is None
            and not (owner.tail or "").strip()
        ):
            return  # <p><br></p> is one blank line; a break would make it two
        self.paragraph.add_run().add_break()
        self.line_start = True

    def image(self, el) -> None:
        blob = _picture_bytes(el.get("src") or "")
        if blob is None:
            return  # only pictures inside the file: never fetch from the network
        style = self.c.style(el)
        if self.paragraph is None:
            self._new_paragraph(self._block_style(el))
        try:
            shape = self.paragraph.add_run().add_picture(io.BytesIO(blob))
        except Exception:  # noqa: BLE001 - an unreadable or unsupported picture
            return
        self.line_start = False
        width = _length(style.get("width") or el.get("width"))
        height = _length(style.get("height") or el.get("height"))
        natural_w, natural_h = shape.width, shape.height
        if width and height:
            w, h = Pt(width), Pt(height)
        elif height:
            w, h = Emu(int(natural_w * Pt(height) / natural_h)), Pt(height)
        elif width:
            w, h = Pt(width), Emu(int(natural_h * Pt(width) / natural_w))
        else:
            w, h = natural_w, natural_h
        if w > self.width:  # never wider than the space it is in
            h, w = Emu(int(h * self.width / w)), Emu(self.width)
        shape.width, shape.height = Emu(int(w)), Emu(int(h))

    # -- tables --
    def table(
        self, rows: list[list], owner, border: str = "", justify: str = ""
    ) -> None:
        self.end_paragraph()
        style = self.c.style(owner)
        columns = max(len(r) for r in rows)
        table = self.container.add_table(rows=len(rows), cols=columns)
        cell_width = Emu(int(self.width / columns))
        tbl_pr = table._tbl.tblPr
        if style.rtl:
            _insert(tbl_pr, OxmlElement("w:bidiVisual"), _TBLPR)
        if m := re.search(r"([\d.]+)(px|pt)\s+\w+\s+(#[0-9a-fA-F]{6})", border):
            size = float(m.group(1)) * (0.75 if m.group(2) == "px" else 1)
            borders = OxmlElement("w:tblBorders")
            edge = OxmlElement("w:bottom")
            edge.set(qn("w:val"), "single")
            edge.set(qn("w:sz"), str(max(2, int(size * 8))))
            edge.set(qn("w:color"), m.group(3).lstrip("#"))
            borders.append(edge)
            _insert(tbl_pr, borders, _TBLPR)
        for r, cells in enumerate(rows):
            for c, el in enumerate(cells):
                cell = table.cell(r, c)
                cell.width = cell_width
                inner = _Builder(self.c, cell, int(cell_width))
                inner.visit(el)
                inner.finish()
                if (
                    justify in ("space-between", "flex-end")
                    and c == len(cells) - 1
                    and len(cells) > 1
                ):
                    for paragraph in cell.paragraphs:
                        self._align(
                            paragraph, "left" if style.rtl else "right", style.rtl
                        )
        self.space_before = 8.0
        self.paragraph = None

    def _list_marker(self, item) -> None:
        """Start a list item's paragraph with its bullet or number."""
        parent = item.getparent()
        siblings = [c for c in parent if c.tag == "li"] if parent is not None else []
        if parent is not None and parent.tag == "ol":
            marker = f"{siblings.index(item) + 1}. "
        else:
            marker = "\u2022 "
        paragraph = self._new_paragraph(self._block_style(item))
        paragraph.paragraph_format.left_indent = Cm(0.7)
        paragraph.paragraph_format.first_line_indent = Cm(-0.7)
        self.text(marker, item)

    # -- walking --
    def visit(self, el) -> None:
        tag = el.tag
        if not isinstance(tag, str) or tag in _SKIP:
            return
        style = self.c.style(el)
        if tag == "br":
            self.line_break(el)
            return
        if tag == "img":
            if el.get("id") == STAMP_ID:
                self.c.stamp = el  # placed on the page once the text is built
            else:
                self.image(el)
            return
        if tag == "table":
            rows = [
                [c for c in tr if c.tag in ("td", "th")]
                for tr in el.iter("tr")
                if any(c.tag in ("td", "th") for c in tr)
            ]
            if rows:
                self.table(rows, el, style.get("border-bottom"))
                return
        children = [c for c in el if isinstance(c.tag, str) and c.tag not in _SKIP]
        if (
            style.get("display") == "flex"
            and style.get("flex-direction") != "column"
            and children
        ):
            self.table(
                [children], el, style.get("border-bottom"), style.get("justify-content")
            )
            return
        block = tag in _BLOCK or style.get("display") == "block"
        if block:
            self.end_paragraph()
            self.blocks.append(el)
            top, _, _, _ = _box(style.get("margin"), style.font_pt)
            top = _length(style.get("margin-top"), style.font_pt) or top
            self.space_before = max(self.space_before, top)
        if tag == "li":
            self._list_marker(el)
        self.text(el.text, el)
        for child in el:
            self.visit(child)
            if child.tail:
                if (
                    child.tag in _BLOCK
                    or child.tag == "table"
                    or (self.c.style(child).get("display") == "flex")
                ):
                    self.end_paragraph()  # text after a block starts a new paragraph
                self.text(child.tail, el)
        if block:
            self.end_paragraph()
            self.blocks.pop()
            _, _, bottom, _ = _box(style.get("margin"), style.font_pt)
            bottom = _length(style.get("margin-bottom"), style.font_pt) or bottom
            self.space_after = max(self.space_after, bottom)

    def finish(self) -> None:
        self.end_paragraph()
        if hasattr(self.container, "paragraphs") and not hasattr(
            self.container, "sections"
        ):
            return
        body = self.container.element.body
        last = [c for c in body if c.tag != qn("w:sectPr")]
        if last and last[-1].tag == qn("w:tbl"):
            self.container.add_paragraph()  # a document may not end with a table


def html_to_docx(source: str, out_path: Path | str) -> Path:
    """Convert filled-in HTML text to a .docx at `out_path`."""
    if not source.strip():
        raise ValueError("The letter is empty.")
    try:
        root = lxml_html.document_fromstring(source)
    except etree.ParserError as e:
        raise ValueError(f"The letter is not valid HTML: {e}") from None
    out_path = Path(out_path)
    _Converter(root).convert(out_path)
    return out_path


# ---- formatted letter text inside a Word letter ----------------------------------

BODY_MARKER = (
    "[[LETTER-BODY-7F3A91]]"  # stands in for {{ body }} while the file is filled
)


def _paragraphs_everywhere(document):
    """Every paragraph of the document body, including those in tables."""
    for paragraph in document.element.body.iter(qn("w:p")):
        yield Paragraph(paragraph, document._body)


def fill_rich_body(
    docx_path: Path | str,
    html: str,
    plain: str,
    font: str | None = None,
    size_pt: float | None = None,
    line_spacing: float | None = None,
) -> None:
    """Put the formatted letter text where BODY_MARKER stands in a filled-in
    Word letter. The new paragraphs take the font size, font and alignment of
    the paragraph that held the placeholder. If the placeholder shares its
    paragraph with other text, only `plain` (no formatting) is put in and the
    paragraph keeps its own look. `font`, `size_pt` and `line_spacing`, when
    given, first restyle a paragraph that holds only the placeholder, so the
    letter text (and only it) gets them."""
    document = open_document(str(docx_path))
    for paragraph in list(_paragraphs_everywhere(document)):
        if BODY_MARKER not in paragraph.text:
            continue
        if paragraph.text.strip() == BODY_MARKER:
            _restyle_paragraph(paragraph, font, size_pt, line_spacing)
            _replace_with_blocks(paragraph, html, line_spacing)
        else:
            for run in paragraph.runs:
                run.text = run.text.replace(BODY_MARKER, plain)
    document.save(str(docx_path))


def _restyle_paragraph(paragraph, font, size_pt, line_spacing) -> None:
    for run in paragraph.runs:
        if font:
            _Converter._font_name(run._r.get_or_add_rPr(), font)
        if size_pt:
            run.font.size = Pt(size_pt)
            size = OxmlElement("w:szCs")
            size.set(qn("w:val"), str(round(size_pt * 2)))
            _insert(run._r.get_or_add_rPr(), size, _RPR)
    if line_spacing:
        paragraph.paragraph_format.line_spacing = line_spacing


def _replace_with_blocks(paragraph, html: str, line_spacing: float | None) -> None:
    p_pr = paragraph._p.pPr
    rtl = p_pr is not None and p_pr.find(qn("w:bidi")) is not None
    run = paragraph.runs[0] if paragraph.runs else None
    size = (run.font.size if run else None) or paragraph.style.font.size
    name = (run.font.name if run else None) or paragraph.style.font.name
    css = f"font-size:{size.pt if size else _DEFAULT_PT:g}pt"
    if name:
        css += f";font-family:'{name}'"
    if line_spacing:
        css += f";line-height:{line_spacing:g}"
    wrapper = (
        f'<html><body dir="{"rtl" if rtl else "ltr"}" style="{css}"><div>{html}</div>'
        "</body></html>"
    )
    with tempfile.TemporaryDirectory() as tmp:
        built = html_to_docx(wrapper, Path(tmp) / "body.docx")
        blocks = [
            copy.deepcopy(e)
            for e in open_document(str(built)).element.body
            if e.tag != qn("w:sectPr")
        ]
    for block in blocks:
        if block.tag == qn("w:p") and p_pr is not None:
            _inherit_paragraph_settings(block, p_pr)
        paragraph._p.addprevious(block)
    paragraph._p.getparent().remove(paragraph._p)


def _inherit_paragraph_settings(block, template_p_pr) -> None:
    """Give a new paragraph the alignment and direction of the template's."""
    target = block.get_or_add_pPr()
    for tag in ("w:bidi", "w:jc", "w:ind"):
        found = template_p_pr.find(qn(tag))
        if found is not None and target.find(qn(tag)) is None:
            _insert(target, copy.deepcopy(found), _PPR)


# ---- page and floating picture in a Word file ---------------------------------


def set_page(
    document, size_mm: tuple[float, float] | None, margins_mm: dict[str, float]
) -> None:
    """Paper size (width, height) and the margins that are given (top, bottom,
    left, right), for every section. Header and footer distances stay."""
    for section in document.sections:
        if size_mm:
            width, height = size_mm
            section.page_width, section.page_height = Mm(width), Mm(height)
            section.orientation = (
                WD_ORIENT.LANDSCAPE if width > height else WD_ORIENT.PORTRAIT
            )
        for side, value in margins_mm.items():
            setattr(section, f"{side}_margin", Mm(value))


def add_floating_picture(
    paragraph, png: bytes, x_mm: float, y_mm: float, w_mm: float, h_mm: float
) -> None:
    """A picture placed from the page's top-left corner, on top of the text,
    that does not move any text. It is anchored in `paragraph`."""
    run = paragraph.add_run()
    inline = run.add_picture(io.BytesIO(png), Mm(w_mm), Mm(h_mm))._inline
    anchor = parse_xml(
        f'<wp:anchor {nsdecls("wp")} distT="0" distB="0" distL="0" distR="0" '
        'simplePos="0" relativeHeight="251659264" behindDoc="0" locked="0" '
        'layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="page"><wp:posOffset>{int(Mm(x_mm))}</wp:posOffset>'
        "</wp:positionH>"
        f'<wp:positionV relativeFrom="page"><wp:posOffset>{int(Mm(y_mm))}</wp:posOffset>'
        "</wp:positionV></wp:anchor>"
    )
    anchor.append(inline.extent)
    effect = OxmlElement("wp:effectExtent")
    for side in ("l", "t", "r", "b"):
        effect.set(side, "0")
    anchor.append(effect)
    anchor.append(OxmlElement("wp:wrapNone"))
    for child in list(inline):  # the picture's name and graphic
        anchor.append(child)
    inline.getparent().replace(inline, anchor)
