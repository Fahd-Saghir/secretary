"""Letter text edited on the page (bold, sizes, lists, text direction).

The editor in the browser hands back HTML. Nothing from it is trusted: this
module rebuilds it from a short list of allowed tags and style settings, so a
pasted web page or a hand-made request can never put scripts, images, links or
odd layout into a letter.

Three forms of the same text are used:
- the plain text (what the Send log shows and what a letter without formatting
  uses),
- the clean HTML (what the letter, the PDF and the Word copy are made from),
- the editor's HTML (what the page shows while typing).
"""

from __future__ import annotations

import re

from lxml import etree
from lxml import html as lxml_html
from markupsafe import Markup, escape

# tags the editor can produce; anything else is replaced by its text
_BLOCKS = {"p", "ul", "ol", "li"}
_INLINE = {"strong", "em", "u", "span", "br"}
_ALIASES = {"b": "strong", "i": "em", "div": "p", "font": "span"}
_DROP_WITH_CONTENT = {"script", "style", "head", "title", "meta", "link", "noscript",
                      "iframe", "object", "embed", "svg", "template"}  # fmt: skip
_ALIGN = {"left", "right", "center", "justify"}
_MIN_PT, _MAX_PT = 6.0, 72.0
# The editing box shows text at this size and the browser sometimes writes it
# into pasted text. It is no real choice (the size list has no 10.5), so it
# means "the letter's own size" and is dropped.
EDITOR_BASE_PT = 10.5
_FONT_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(pt|px)\s*$", re.IGNORECASE)
_FONT_TAG_PT = {"1": 8, "2": 10, "3": 12, "4": 14, "5": 18, "6": 24, "7": 36}
_MAX_LENGTH = 200_000


def _declarations(style: str) -> dict[str, str]:
    result = {}
    for part in style.split(";"):
        name, sep, value = part.partition(":")
        if sep:
            result[name.strip().lower()] = value.strip().lower()
    return result


def _size_pt(value: str) -> str | None:
    """'16px' or '12pt' as a clean 'N pt' size, or None if not usable."""
    match = _FONT_SIZE.match(value)
    if not match:
        return None
    number = float(match.group(1))
    if match.group(2).lower() == "px":
        number = number * 0.75
    if number == EDITOR_BASE_PT:
        return None
    number = min(max(number, _MIN_PT), _MAX_PT)
    return f"{number:g}pt"


def _clean_style(element) -> str:
    """The style settings of an element that we keep, as a style attribute."""
    settings = _declarations(element.get("style", ""))
    kept = []
    if size := _size_pt(settings.get("font-size", "")):
        kept.append(f"font-size:{size}")
    size_tag = element.get("size")  # <font size="5"> from old-style pastes
    if size_tag in _FONT_TAG_PT and not kept:
        kept.append(f"font-size:{_FONT_TAG_PT[size_tag]}pt")
    if element.tag != "span":
        if settings.get("text-align") in _ALIGN:
            kept.append(f"text-align:{settings['text-align']}")
        if settings.get("direction") in ("ltr", "rtl"):
            kept.append(f"direction:{settings['direction']}")
    return ";".join(kept)


def _direction(element) -> str:
    direction = (element.get("dir") or "").lower()
    if direction in ("ltr", "rtl"):
        return direction
    return _declarations(element.get("style", "")).get("direction", "")


def _emphasis(element) -> set[str]:
    """Bold, italic or underline set with style settings instead of tags."""
    settings = _declarations(element.get("style", ""))
    found = set()
    weight = settings.get("font-weight", "")
    if weight == "bold" or (weight.isdigit() and int(weight) >= 600):
        found.add("strong")
    if settings.get("font-style") == "italic":
        found.add("em")
    if "underline" in settings.get(
        "text-decoration", ""
    ) or "underline" in settings.get("text-decoration-line", ""):
        found.add("u")
    return found


def _clean(source, parent) -> None:
    """Copy the allowed parts of `source`'s children into `parent`."""
    if source.text:
        _add_text(parent, source.text)
    for child in source:
        tag = child.tag if isinstance(child.tag, str) else ""
        tag = tag.lower()
        if tag in _DROP_WITH_CONTENT or not tag:
            pass  # comments, scripts and the like vanish with their content
        else:
            tag = _ALIASES.get(tag, tag)
            wrappers = _emphasis(child)
            if tag in _BLOCKS | _INLINE and not (
                tag == "span" and not _clean_style(child)  # a bare span is noise
            ):
                target = etree.SubElement(parent, tag)
                if tag == "br":
                    pass
                else:
                    if tag in ("p", "li", "ul", "ol") and (
                        direction := _direction(child)
                    ):
                        target.set("dir", direction)
                    if style := _clean_style(child):
                        target.set("style", style)
                    # bold/italic/underline written as style settings
                    inner = target
                    for wrap in sorted(wrappers - {target.tag}):
                        inner = etree.SubElement(inner, wrap)
                    _clean(child, inner)
            else:  # an unknown tag keeps only its text (and its formatting)
                inner = parent
                if wrappers:
                    for wrap in sorted(wrappers):
                        inner = etree.SubElement(inner, wrap)
                _clean(child, inner)
        if child.tail:
            _add_text(parent, child.tail)


def _add_text(parent, text: str) -> None:
    if len(parent):
        last = parent[-1]
        last.tail = (last.tail or "") + text
    else:
        parent.text = (parent.text or "") + text


def _paragraphs(root) -> None:
    """Wrap loose text and inline items in paragraphs; remove empty list parts."""
    items: list = []
    if root.text and root.text.strip():
        items.append(root.text)
    root.text = None
    items.extend(root)
    new_children = []
    current = None
    for item in items:
        if isinstance(item, str) or item.tag not in ("p", "ul", "ol"):
            if current is None:
                current = etree.Element("p")
                new_children.append(current)
            if isinstance(item, str):
                _add_text(current, item)
            else:
                tail = item.tail
                item.tail = None
                current.append(item)
                if tail:
                    _add_text(current, tail)
        else:
            current = None
            tail = item.tail
            item.tail = None
            new_children.append(item)
            if tail and tail.strip():
                current = etree.Element("p")
                current.text = tail
                new_children.append(current)
    for child in list(root):
        root.remove(child)
    for child in new_children:
        root.append(child)


def _lift_nested(root) -> None:
    """A paragraph inside a paragraph (from pasted pages) becomes its sibling."""
    for p in list(root.iter("p")):
        parent = p.getparent()
        if parent is not None and parent.tag == "p":
            grand = parent.getparent()
            position = grand.index(parent) + 1
            grand.insert(position, p)


def _tidy_lists(root) -> None:
    for tag in ("ul", "ol"):
        for lst in list(root.iter(tag)):
            for child in list(lst):
                if child.tag != "li":  # text or paragraphs straight in a list
                    item = etree.Element("li")
                    lst.replace(child, item)
                    item.text = child.text
                    for sub in child:
                        item.append(sub)
            if len(lst) == 0:
                lst.getparent().remove(lst)
    for item in list(root.iter("li")):
        for p in list(item.iter("p")):  # <li><p>text</p></li> -> <li>text</li>
            if p.getparent() is item:
                p.tag = "span"
                for attr in ("style", "dir"):
                    if attr in p.attrib:
                        item.set(
                            "style" if attr == "style" else "dir", p.attrib.pop(attr)
                        )
        if item.getparent() is not None and item.getparent().tag not in ("ul", "ol"):
            item.tag = "p"


def clean_html(html: str | None) -> str:
    """The allowed formatting of `html`, as clean HTML made of paragraphs and
    lists. Empty input gives an empty string."""
    if not html or not html.strip():
        return ""
    html = html[:_MAX_LENGTH]
    try:
        fragment = lxml_html.fragment_fromstring(html, create_parent="div")
    except (etree.ParserError, ValueError):
        return ""
    root = etree.Element("div")
    _clean(fragment, root)
    _paragraphs(root)
    _lift_nested(root)
    _tidy_lists(root)
    out = "".join(etree.tostring(c, encoding="unicode", method="html") for c in root)
    return out.strip()


def is_blank(html: str | None) -> bool:
    return not to_text(html).strip()


def to_text(html: str | None) -> str:
    """The plain text of clean HTML: one line per paragraph or list item."""
    if not html or not html.strip():
        return ""
    fragment = lxml_html.fragment_fromstring(html, create_parent="div")
    lines: list[str] = []

    def walk(node, prefix: str = "") -> None:
        for child in node:
            if child.tag in ("ul", "ol"):
                for number, item in enumerate(child, 1):
                    mark = f"{number}. " if child.tag == "ol" else "- "
                    lines.append(mark + _inline_text(item).strip())
            elif child.tag == "p":
                lines.append(_inline_text(child).rstrip())

    walk(fragment)
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _inline_text(element) -> str:
    parts = [element.text or ""]
    for child in element:
        parts.append("\n" if child.tag == "br" else _inline_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def from_text(text: str) -> str:
    """Plain text as editor HTML: a paragraph for each line, kept blank lines."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").strip().split("\n")
    return "".join(
        f"<p>{escape(line)}</p>" if line.strip() else "<p><br></p>" for line in lines
    )


def for_letter(html: str) -> Markup:
    """Clean HTML ready to go into a letter, marked safe for the template fill.
    Paragraphs get no outside space of their own (blank lines are paragraphs, as
    on the editing page), so the PDF spaces them like the page shows."""
    fragment = lxml_html.fragment_fromstring(html, create_parent="div")
    for element in fragment.iter("p", "ul", "ol"):
        style = element.get("style")
        element.set("style", "margin:0" + (";" + style if style else ""))
    return Markup(
        "".join(etree.tostring(c, encoding="unicode", method="html") for c in fragment)
    )
