"""The editable Word copy made from an HTML letter, without Word."""

import base64

import pytest
from docx import Document

from secretary.services import word_copy

PIXEL = base64.b64encode(
    bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000d49444154789c6360f8cfc0000003010100c9fe92ef"
        "0000000049454e44ae426082"
    )
).decode()

ARABIC_LETTER = f"""<!DOCTYPE html>
<html dir="rtl"><head><style>
@page {{ size: A4; margin: 1.6cm 2cm 2.4cm 2cm;
  @bottom-center {{ content: "P.O.Box 1 | info@example.com"; }} }}
body {{ font-family: Arial, sans-serif; font-size: 11pt; line-height: 1.4; }}
.head {{ display: flex; justify-content: space-between;
        border-bottom: 2px solid #1a3d7c; }}
.head img {{ height: 40pt; }}
.b {{ font-weight: bold; }}
</style></head><body>
<div class="head"><div><b>شركة الاختبار</b><br>TEST CO.</div>
<img src="data:image/png;base64,{PIXEL}"></div>
<p class="b">المرجع: <span dir="ltr">SRM/R18/001</span></p>
<p>الموضوع : طلب</p>
<div class="body">السطر الأول<br>Second line 1,500</div>
<img class="stamp" style="width: 4cm" src="data:image/png;base64,{PIXEL}">
</body></html>"""


def _convert(tmp_path, html):
    return Document(str(word_copy.html_to_docx(html, tmp_path / "out.docx")))


def test_text_lines_and_bold_are_kept(tmp_path):
    doc = _convert(tmp_path, ARABIC_LETTER)
    texts = [p.text for p in doc.paragraphs]
    assert "المرجع: SRM/R18/001" in texts
    assert "السطر الأول\nSecond line 1,500" in texts
    ref = next(p for p in doc.paragraphs if p.text.startswith("المرجع"))
    assert ref.runs[0].bold


def test_arabic_letter_is_right_to_left(tmp_path):
    doc = _convert(tmp_path, ARABIC_LETTER)
    ref = next(p for p in doc.paragraphs if p.text.startswith("المرجع"))
    assert (
        ref._p.pPr.find(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}bidi"
        )
        is not None
    )
    assert ref.runs[0].font.rtl  # Arabic words use the right-to-left settings
    assert not ref.runs[1].font.rtl  # the reference number stays left-to-right


def test_header_blocks_become_a_table_and_pictures_are_embedded(tmp_path):
    doc = _convert(tmp_path, ARABIC_LETTER)
    assert len(doc.tables) == 1
    first, _logo = doc.tables[0].rows[0].cells
    assert "شركة الاختبار" in first.text and "TEST CO." in first.text
    assert len(doc.inline_shapes) == 2  # header logo and stamp
    assert abs(doc.inline_shapes[1].width - 4 * 360000) < 2000  # 4 cm


def test_page_margins_and_footer_follow_the_template(tmp_path):
    doc = _convert(tmp_path, ARABIC_LETTER)
    section = doc.sections[0]
    assert round(section.left_margin.cm, 1) == 2.0
    assert round(section.top_margin.cm, 1) == 1.6
    assert section.footer.paragraphs[0].text == "P.O.Box 1 | info@example.com"


def test_only_embedded_pictures_are_used(tmp_path):
    html = (
        "<body><p>Hi</p><img src='http://example.com/x.png'>"
        "<img src='file:///C:/secret.png'><img src='data:image/png;base64,@@@'></body>"
    )
    doc = _convert(tmp_path, html)
    assert len(doc.inline_shapes) == 0
    assert [p.text for p in doc.paragraphs] == ["Hi"]


def test_plain_english_letter_without_styles(tmp_path):
    doc = _convert(tmp_path, "<p>Dear Sam,</p><p>Thanks.<br>Regards</p>")
    assert [p.text for p in doc.paragraphs] == ["Dear Sam,", "Thanks.\nRegards"]


def test_empty_or_broken_input_is_refused(tmp_path):
    with pytest.raises(ValueError):
        word_copy.html_to_docx("   ", tmp_path / "x.docx")


def test_make_word_copy_copies_word_letters_and_converts_html(tmp_path):
    html = tmp_path / "letter.html"
    html.write_text("<p>Hello</p>", encoding="utf-8")
    made = word_copy.make_word_copy(html, tmp_path / "a" / "letter.docx")
    assert Document(str(made)).paragraphs[0].text == "Hello"
    word = tmp_path / "w.docx"
    Document().save(str(word))
    copy = word_copy.make_word_copy(word, tmp_path / "b" / "w.docx")
    assert copy.read_bytes() == word.read_bytes()
