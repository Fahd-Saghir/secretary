"""Letter text edited on the page: cleaning, plain text, and the Word copy."""

import pytest
from docx import Document as open_docx

from secretary.services import rich_text, word_copy


def test_formatting_is_kept_and_normalised():
    out = rich_text.clean_html(
        "<div>Hello <b>bold</b> <i>it</i> <u>un</u></div>"
        "<p style='text-align:right;font-size:16px'>Right</p>"
    )
    assert out == (
        "<p>Hello <strong>bold</strong> <em>it</em> <u>un</u></p>"
        '<p style="font-size:12pt;text-align:right">Right</p>'
    )


@pytest.mark.parametrize(
    "dirty",
    [
        "<script>alert(1)</script><p>x</p>",
        "<p onclick='evil()'>x</p>",
        "<p>x<img src='http://evil/x.png'></p>",
        "<iframe src='http://evil'></iframe><p>x</p>",
        "<p style='background:url(http://evil/x)'>x</p>",
        "<a href='javascript:evil()'>x</a>",
        "<style>p{display:none}</style><p>x</p>",
    ],
)
def test_nothing_dangerous_survives(dirty):
    out = rich_text.clean_html(dirty)
    for bad in ("script", "onclick", "evil", "<img", "iframe", "<a ", "<style", "url("):
        assert bad not in out
    assert rich_text.to_text(out).startswith("x")


def test_sizes_are_limited_and_unknown_styles_dropped():
    out = rich_text.clean_html(
        "<p style='font-size:999pt;color:red;position:fixed'>x</p>"
    )
    assert out == '<p style="font-size:72pt">x</p>'


def test_style_settings_become_tags_and_old_font_tags_become_sizes():
    out = rich_text.clean_html(
        "<span style='font-weight:700;font-style:italic'>a</span><font size='5'>b</font>"
    )
    assert "<strong>" in out and "<em>" in out and "font-size:18pt" in out


def test_direction_is_kept_for_arabic_paragraphs():
    out = rich_text.clean_html("<p dir='rtl' style='direction:rtl'>مرحبا</p>")
    assert 'dir="rtl"' in out and "direction:rtl" in out


def test_plain_text_round_trip():
    html = rich_text.from_text("Dear Sir,\n\nSecond <b>line</b>")
    assert "&lt;b&gt;" in html  # typed angle brackets are text, not tags
    assert rich_text.to_text(html) == "Dear Sir,\n\nSecond <b>line</b>"


def test_lists_become_text_lines():
    html = rich_text.clean_html("<ul><li>a</li><li>b</li></ul><ol><li>c</li></ol>")
    assert rich_text.to_text(html) == "- a\n- b\n1. c"


def test_blank_and_junk_input():
    assert rich_text.clean_html("") == "" and rich_text.clean_html(None) == ""
    assert rich_text.is_blank("<p><br></p><p> </p>")
    assert not rich_text.is_blank("<p>x</p>")


def test_letter_html_has_no_outside_paragraph_space():
    out = str(
        rich_text.for_letter('<p style="text-align:right">a</p><ul><li>b</li></ul>')
    )
    assert 'style="margin:0;text-align:right"' in out and '<ul style="margin:0">' in out


def test_word_copy_keeps_bold_sizes_lists_and_single_blank_lines(tmp_path):
    body = rich_text.for_letter(
        rich_text.clean_html(
            "<p>Dear <b>Sam</b></p><p><br></p>"
            "<p style='font-size:20px;text-align:center'>Big</p>"
            "<ul><li>one</li></ul><ol><li>two</li></ol>"
        )
    )
    out = word_copy.html_to_docx(
        f"<html><body><div>{body}</div></body></html>", tmp_path / "x.docx"
    )
    paragraphs = open_docx(str(out)).paragraphs
    texts = [p.text for p in paragraphs]
    assert texts[:2] == ["Dear Sam", ""]  # the blank line is one empty paragraph
    assert any(r.bold and r.text == "Sam" for r in paragraphs[0].runs)
    big = next(p for p in paragraphs if p.text == "Big")
    assert big.runs[0].font.size.pt == 15 and big.alignment == 1  # centred
    assert "• one" in texts and "1. two" in texts


def _word_letter(tmp_path, body_line="{{ body }}", rtl=False):
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.shared import Pt

    doc = Document()
    doc.add_paragraph("Ref {{ ref }}")
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(body_line)
    run.font.size = Pt(13)
    run.font.name = "Arial"
    if rtl:
        paragraph._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
    doc.add_paragraph("Regards")
    path = tmp_path / "letter.docx"
    doc.save(str(path))
    return path


def test_formatted_text_goes_into_a_word_letter(tmp_path):
    from secretary.services import documents

    html = rich_text.clean_html("<p>Dear <b>Sam</b></p><p><br></p><p>Line two</p>")
    context = {"ref": "R/1", "body": "Dear Sam\n\nLine two", "body_html": html}
    out = documents.render_docx(_word_letter(tmp_path), context, tmp_path / "out.docx")
    paragraphs = open_docx(str(out)).paragraphs
    assert [p.text for p in paragraphs] == [
        "Ref R/1", "Dear Sam", "", "Line two", "Regards",
    ]  # fmt: skip
    dear = paragraphs[1]
    assert any(r.bold and r.text == "Sam" for r in dear.runs)
    assert dear.runs[0].font.size.pt == 13  # the template's own size
    assert dear.runs[0].font.name == "Arial"
    assert "LETTER-BODY" not in "".join(p.text for p in paragraphs)


def test_word_letter_without_edits_is_unchanged(tmp_path):
    from secretary.services import documents

    context = {"ref": "R/1", "body": "Plain\ntext", "body_html": ""}
    out = documents.render_docx(_word_letter(tmp_path), context, tmp_path / "out.docx")
    assert open_docx(str(out)).paragraphs[1].text == "Plain\ntext"


def test_placeholder_sharing_a_line_gets_plain_text(tmp_path):
    from secretary.services import documents

    html = rich_text.clean_html("<p>Dear <b>Sam</b></p>")
    context = {"ref": "R/1", "body": "Dear Sam", "body_html": html}
    path = _word_letter(tmp_path, body_line="To: {{ body }}!")
    out = documents.render_docx(path, context, tmp_path / "out.docx")
    assert open_docx(str(out)).paragraphs[1].text == "To: Dear Sam!"


def test_arabic_word_letter_keeps_right_to_left(tmp_path):
    from docx.oxml.ns import qn

    from secretary.services import documents

    html = rich_text.clean_html("<p>مرحبا <b>بكم</b></p>")
    context = {"ref": "R/1", "body": "مرحبا بكم", "body_html": html}
    path = _word_letter(tmp_path, rtl=True)
    out = documents.render_docx(path, context, tmp_path / "out.docx")
    paragraph = open_docx(str(out)).paragraphs[1]
    assert paragraph.text == "مرحبا بكم"
    assert paragraph._p.pPr.find(qn("w:bidi")) is not None


def test_the_editing_boxs_own_size_is_not_a_choice():
    """The browser writes the box's 10.5pt into pasted text: it must not override
    the letter's own font size."""
    out = rich_text.clean_html(
        '<p>a <strong style="font-size: 10.5pt">b</strong> '
        '<span style="font-size: 10.5pt">c</span> <span style="font-size:14pt">d</span></p>'
    )
    assert out == '<p>a <strong>b</strong> c <span style="font-size:14pt">d</span></p>'


def test_text_after_an_unwanted_tag_is_kept():
    out = rich_text.clean_html("<p>see <a href='http://x'>this link</a> now</p>")
    assert out == "<p>see this link now</p>"
