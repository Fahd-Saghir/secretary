"""Letter style (paper, margins, font, stamp) and the variable reference."""

import datetime as dt
import io
import re
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
import streamlit as st
from conftest import install_letters
from docx import Document
from docx.shared import Pt
from openpyxl import load_workbook
from PIL import Image
from sqlalchemy import func, select
from streamlit.testing.v1 import AppTest

import secretary.ui
from secretary.db import init_db, make_engine, session_scope
from secretary.db.models import LetterStyle
from secretary.services import (
    cover,
    custom_fields,
    documents,
    letter_style,
    rich_text,
    variables,
    word_copy,
)
from secretary.services import message_types as mts

PAGES = Path(secretary.ui.__file__).parent / "pages"
TODAY = dt.date(2026, 12, 4)
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"

HTML_LETTER = (
    "<html><head><style>@page { size: A4; margin: 20mm; "
    '@bottom-center { content: "Footer line"; } } '
    "</style></head><body><h1>Letterhead</h1><p>{{ ref }}</p>"
    "<div>{{ body }}</div></body></html>"
)


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


def png(width=300, height=200, fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (200, 0, 0)).save(out, fmt)
    return out.getvalue()


def fake_pdf_engine(monkeypatch):
    """HTML letters become a fake PDF, so no WeasyPrint is needed."""

    def fake(html_path, pdf_path):
        Path(pdf_path).write_bytes(b"%PDF-1.4 x")
        return Path(pdf_path)

    monkeypatch.setattr(documents, "html_pdf_available", lambda: True)
    monkeypatch.setattr(documents, "html_to_pdf", fake)


def stamp_style(**changes) -> letter_style.Style:
    base = letter_style.Style(
        stamp_png=letter_style.normalise_stamp(png()), stamp_width_mm=40.0
    )
    return replace(base, **changes)


def context(session, language="en", body="Dear Sir,\n\nSecond paragraph."):
    context = mts._sample_context(session, language, False, "Subject", body)
    context["official"] = True
    return context


def xml_of(path: Path, part="word/document.xml") -> str:
    with zipfile.ZipFile(path) as z:
        return z.read(part).decode("utf-8")


def word_document_xml(content: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        return z.read("word/document.xml")


def anchors(path: Path):
    return list(Document(str(path)).element.body.iter(WP + "anchor"))


def body_paragraph(document, text="Dear Sir"):
    return next(p for p in document.paragraphs if text in p.text)


# ---- R1 variable reference -----------------------------------------------------


def test_r1_every_required_variable_has_a_row():
    names = {v.name for v in variables.VARIABLES}
    wanted = {
        "ref", "date", "date_long", "date_iso", "subject", "body", "official",
        "client.name", "project.name", "project.code", "project.notes",
        "authority.name", "authority.address", "contact.title", "contact.name",
        "contact.email", "contacts", "recipient", "amount", "due_date",
    }  # fmt: skip
    assert wanted <= names
    for v in variables.VARIABLES:
        assert v.description and v.example
        for place in variables.PLACES:
            assert getattr(v, place) in (variables.YES, variables.NO, variables.INVOICE)


def test_r1_custom_project_fields_are_listed_with_their_label():
    rows = variables.reference_rows([("po_number", "PO Number", "PO-1")])
    row = next(r for r in rows if r["Variable"] == "{{ project.po_number }}")
    assert row["What it prints"] == "Project field: PO Number"
    assert row["Example"] == "PO-1"
    assert len(rows) == len(variables.VARIABLES) + 1


def test_r1_search_filters_rows_and_can_find_nothing():
    rows = variables.reference_rows([])
    found = variables.search(rows, " CONTACT ")
    assert found and all("contact" in r["Variable"].lower() or
                         "contact" in r["What it prints"].lower() or
                         "contact" in r["Example"].lower() for r in found)  # fmt: skip
    assert variables.search(rows, "zzz") == []
    assert variables.search(rows, "") == rows


def test_r1_allowed_names_come_from_the_table(session):
    assert custom_fields.RESERVED_KEYS == variables.BUILT_IN_NAMES
    plain = mts.create_message_type(session, "NOC", "en")
    invoice = mts.create_message_type(session, "Invoice", "en", tracked_as_invoice=True)
    assert mts.allowed_placeholders(plain) == variables.allowed_names("text", False)
    assert mts.allowed_placeholders(invoice) == variables.allowed_names("text", True)
    assert {"amount", "due_date"} <= mts.allowed_placeholders(invoice)
    assert not {"amount", "due_date"} & mts.allowed_placeholders(plain)
    with pytest.raises(ValueError):
        variables.allowed_names("elsewhere", False)


def test_r1_a_name_listed_as_available_renders_and_the_others_are_refused(session):
    ctx = context(session)
    ctx.update({"amount": "1", "due_date": "2026-12-31"})
    plain = mts.create_message_type(session, "NOC", "en")
    template = plain.templates[0]
    for v in variables.VARIABLES:
        top = v.name.split(".")[0]
        text = "{{ " + v.name + " }}"
        template.subject_template = template.body_template = text
        problems = mts.check_template(plain, template)
        usable = v.text == variables.YES
        assert (not any("unknown" in p for p in problems)) == usable, v.name
        if usable:
            documents.render_text(text, ctx)
        note_ok = v.note == variables.YES
        try:
            cover.save_cover_note("en", text)
        except ValueError as e:
            assert not note_ok and "Unknown placeholders" in str(e), (v.name, e)
        else:
            assert note_ok, v.name
        assert (
            top in variables.allowed_names("letter", True) or v.letter == variables.NO
        )


def test_r1_excel_has_the_same_rows():
    rows = variables.reference_rows([("po", "PO", "1")])
    sheet = load_workbook(io.BytesIO(variables.to_xlsx(rows))).active
    assert sheet.title == "Variables"
    values = list(sheet.values)
    assert list(values[0]) == list(rows[0])
    assert [dict(zip(values[0], r, strict=True)) for r in values[1:]] == rows


def test_r1_letter_report_lists_used_unknown_and_missing(session):
    assert mts.letter_report("en") is None
    mts.store_letter_template("en", b"<p>{{ ref }} {{ foo }}</p>", "html")
    report = mts.letter_report("en")
    assert report.used == {"ref", "foo"} and report.unknown == {"foo"}
    problems = " ".join(mts.letter_problems("en"))
    assert "foo" in problems and "no {{ body }}" in problems


def test_r1_letter_without_ref_still_counts_as_usable():
    mts.store_letter_template("en", b"<div>{{ body }}</div>", "html")
    assert mts.letter_problems("en") == []
    assert "ref" not in mts.letter_report("en").used


# ---- R2 stamp -----------------------------------------------------------------


def test_r2_png_and_jpg_are_stored_as_png():
    for fmt in ("PNG", "JPEG"):
        out = letter_style.normalise_stamp(png(fmt=fmt))
        assert Image.open(io.BytesIO(out)).format == "PNG"


def test_r2_bad_or_big_files_are_refused_and_nothing_changes(session):
    gif = io.BytesIO()
    Image.new("P", (5, 5)).save(gif, "GIF")
    for content in (b"not an image", gif.getvalue()):
        with pytest.raises(ValueError, match="PNG or JPG"):
            letter_style.normalise_stamp(content)
    with pytest.raises(ValueError, match="5 MB"):
        letter_style.normalise_stamp(b"x" * (letter_style.MAX_STAMP_BYTES + 1))
    assert not letter_style.has_app_stamp("en")
    assert session.scalar(select(func.count()).select_from(LetterStyle)) == 0


def test_r2_huge_pixel_count_is_refused(monkeypatch):
    monkeypatch.setattr(letter_style, "MAX_STAMP_PIXELS", 100)
    with pytest.raises(ValueError, match="too many pixels"):
        letter_style.normalise_stamp(png(20, 20))


PAGE = letter_style.Page(210, 297, 20, 15, 25, 30)


@pytest.mark.parametrize(
    "position, x, y",
    [
        ("top-left", 30, 20),
        ("top-right", 210 - 15 - 40, 20),
        ("bottom-left", 30, 297 - 25 - 40 * 2 / 3),
        ("bottom-right", 210 - 15 - 40, 297 - 25 - 40 * 2 / 3),
        ("centre", 30 + (165 - 40) / 2, 20 + (252 - 40 * 2 / 3) / 2),
    ],
)
def test_r2_presets_sit_inside_the_margins(position, x, y):
    placed = letter_style.place_stamp(stamp_style(stamp_position=position), PAGE)
    assert (placed.x, placed.y) == (pytest.approx(x), pytest.approx(y))
    assert placed.width == pytest.approx(40)


def test_r2_custom_uses_the_offsets_and_presets_are_nudged_by_them():
    custom = stamp_style(stamp_position="custom", stamp_x_mm=12, stamp_y_mm=34)
    placed = letter_style.place_stamp(custom, PAGE)
    assert (placed.x, placed.y) == (12, 34)
    nudged = stamp_style(stamp_position="top-left", stamp_x_mm=5, stamp_y_mm=-10)
    placed = letter_style.place_stamp(nudged, replace(PAGE, top=40))
    assert (placed.x, placed.y) == (35, 30)


def test_r2_rotation_turns_clockwise_and_enlarges_the_box():
    flat = letter_style.place_stamp(stamp_style(), PAGE)
    turned = letter_style.place_stamp(stamp_style(stamp_rotation=30), PAGE)
    assert turned.width > flat.width and turned.height > flat.height
    right = letter_style.place_stamp(stamp_style(stamp_rotation=90 - 45 * 2), PAGE)
    assert right.width == pytest.approx(flat.width)
    # a stamp with a red patch at the top: clockwise moves that patch to the right
    corner = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    corner.paste((255, 0, 0, 255), (70, 0, 130, 40))
    data = io.BytesIO()
    corner.save(data, "PNG")
    style = stamp_style(stamp_png=data.getvalue(), stamp_rotation=40)
    image = Image.open(io.BytesIO(letter_style.place_stamp(style, PAGE).png))
    red = [x for x in range(image.width) for y in range(image.height)
           if image.getpixel((x, y))[0] > 200 and image.getpixel((x, y))[3] > 200]  # fmt: skip
    assert sum(red) / len(red) > image.width / 2 + 20  # the patch is on the right


@pytest.mark.parametrize(
    "changes",
    [
        {"stamp_position": "custom", "stamp_x_mm": 200},
        {"stamp_position": "custom", "stamp_y_mm": -1},
        {"stamp_width_mm": 300},
    ],
)
def test_r2_outside_the_page_is_refused_and_nothing_is_saved(session, changes):
    install_letters("en")
    with pytest.raises(ValueError, match="outside the page"):
        letter_style.save_style(
            session, "en", stamp_style(**changes), mts.letter_path("en")
        )
    assert session.scalar(select(func.count()).select_from(LetterStyle)) == 0
    assert not letter_style.has_app_stamp("en")


def test_r2_save_load_and_remove_a_stamp(session):
    install_letters("en")
    style = stamp_style(stamp_position="top-left", stamp_rotation=10)
    letter_style.save_style(session, "en", style, mts.letter_path("en"))
    loaded = letter_style.load_style(session, "en")
    assert loaded == style and letter_style.has_app_stamp("en")
    letter_style.remove_stamp("en")
    again = letter_style.load_style(session, "en")
    assert again.stamp_png is None and again.stamp_position == "top-left"


def test_r2_an_unreadable_stamp_file_is_reported_not_skipped(session):
    path = letter_style.stamp_path("en")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"broken")
    with pytest.raises(ValueError, match="cannot be read"):
        letter_style.load_style(session, "en")


def test_r2_word_letter_official_has_one_floating_stamp_and_the_same_text(
    session, tmp_path
):
    install_letters("en")
    ctx = context(session)
    plain = documents.render_docx(mts.letter_path("en"), ctx, tmp_path / "a.docx")
    styled = documents.render_docx(
        mts.letter_path("en"), ctx, tmp_path / "b.docx", stamp_style()
    )
    (anchor,) = anchors(styled)
    horizontal = anchor.find(WP + "positionH")
    assert horizontal.get("relativeFrom") == "page"
    assert anchor.find(WP + "wrapNone") is not None
    width = int(anchor.find(WP + "extent").get("cx"))
    assert width == pytest.approx(40 * 36000, abs=2)
    assert not Document(str(styled)).inline_shapes
    assert [p.text for p in Document(str(styled)).paragraphs] == [
        p.text for p in Document(str(plain)).paragraphs
    ]
    # right edge of the stamp sits on the right margin (page 215.9, margin 31.75)
    x = int(horizontal.find(WP + "posOffset").text)
    assert (x + width) / 36000 == pytest.approx(215.9 - 31.75, abs=0.1)


def test_r2_unofficial_letter_has_no_app_stamp(session, tmp_path):
    install_letters("en")
    ctx = context(session) | {"official": False}
    styled = documents.render_docx(
        mts.letter_path("en"), ctx, tmp_path / "b.docx", stamp_style()
    )
    assert anchors(styled) == []
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    out = documents.render_html(
        mts.letter_path("en"), ctx, tmp_path / "b.html", stamp_style()
    )
    assert "secretary-stamp" not in out.read_text(encoding="utf-8")


def test_r2_html_letter_has_an_absolute_stamp_placed_from_the_margins(
    session, tmp_path
):
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    out = documents.render_html(
        mts.letter_path("en"), context(session), tmp_path / "b.html", stamp_style()
    )
    html = out.read_text(encoding="utf-8")
    (tag,) = re.findall(r'<img id="secretary-stamp"[^>]*>', html)
    assert "position:absolute" in tag
    # A4 with 20 mm margins, 40 x 26.67 mm at the bottom right
    assert "left:130.00mm" in tag and "top:230.33mm" in tag
    assert 'data-x-mm="150.00"' in tag and 'data-y-mm="250.33"' in tag
    assert html.index("secretary-stamp") < html.index("<h1>")  # on top, out of flow


def test_r2_word_copy_of_an_html_letter_carries_a_floating_stamp(session, tmp_path):
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    out = documents.render_html(
        mts.letter_path("en"), context(session), tmp_path / "b.html", stamp_style()
    )
    copy = word_copy.make_word_copy(out, tmp_path / "copy.docx")
    (anchor,) = anchors(copy)
    assert int(anchor.find(WP + "positionH").find(WP + "posOffset").text) == (
        pytest.approx(150 * 36000, abs=2)
    )
    assert not Document(str(copy)).inline_shapes


def test_r2_word_copy_of_a_word_letter_keeps_the_stamp(session, tmp_path):
    install_letters("en")
    styled = documents.render_docx(
        mts.letter_path("en"), context(session), tmp_path / "b.docx", stamp_style()
    )
    copy = word_copy.make_word_copy(styled, tmp_path / "copy.docx")
    assert len(anchors(copy)) == 1


def test_r2_no_stamp_or_a_removed_stamp_renders_as_today(session, tmp_path):
    install_letters("en")
    ctx = context(session)
    plain = documents.render_docx(mts.letter_path("en"), ctx, tmp_path / "a.docx")
    letter_style.save_style(session, "en", stamp_style(), mts.letter_path("en"))
    letter_style.remove_stamp("en")
    style = letter_style.load_style(session, "en")
    after = documents.render_docx(
        mts.letter_path("en"), ctx, tmp_path / "b.docx", style
    )
    assert xml_of(after) == xml_of(plain)


@pytest.mark.skipif(not documents.word_available(), reason="needs Word")
def test_r2_word_pdf_with_a_stamp_is_created(session, tmp_path):
    install_letters("en")
    files = documents.render_files(
        mts.letter_path("en"), context(session), tmp_path, "x", stamp_style()
    )
    assert files.pdf_error == "" and files.pdf_path.stat().st_size > 1000


@pytest.mark.skipif(not documents.html_pdf_available(), reason="needs WeasyPrint")
def test_r2_weasyprint_places_the_stamp_on_page_one(session, tmp_path):
    import weasyprint

    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    long_text = "\n".join(["A long paragraph of text."] * 120)
    out = documents.render_html(
        mts.letter_path("en"),
        context(session, body=long_text),
        tmp_path / "b.html",
        stamp_style(),
    )
    pages = weasyprint.HTML(filename=str(out)).render().pages

    def stamp_boxes(box):
        found = [box] if box.element_tag == "img" else []
        for child in getattr(box, "children", []):
            found += stamp_boxes(child)
        return found

    assert len(pages) > 1
    (image,) = stamp_boxes(pages[0]._page_box)
    assert image.position_x / 96 * 25.4 == pytest.approx(150, abs=1)
    assert image.position_y / 96 * 25.4 == pytest.approx(250.33, abs=1)
    assert not stamp_boxes(pages[1]._page_box)


# ---- R3 page and text ----------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"margin_top_mm": -1},
        {"margin_left_mm": 61},
        {"font_size_pt": 7},
        {"font_size_pt": 21},
        {"line_spacing": 0.9},
        {"line_spacing": 2.1},
        {"font": "Comic Sans"},
        {"paper": "A3"},
        {"stamp_rotation": 50},
        {"font_size_pt": float("nan")},
    ],
)
def test_r3_out_of_range_values_are_refused_and_nothing_is_saved(session, changes):
    install_letters("en")
    with pytest.raises(ValueError):
        letter_style.save_style(
            session, "en", letter_style.Style(**changes), mts.letter_path("en")
        )
    assert session.scalar(select(func.count()).select_from(LetterStyle)) == 0


def test_r3_message_names_the_field_and_its_range():
    with pytest.raises(ValueError, match="Top margin must be between 0 and 60 mm"):
        letter_style.validate(letter_style.Style(margin_top_mm=70))


def test_r3_word_letter_gets_paper_margins_font_size_and_spacing(session, tmp_path):
    install_letters("en")
    ctx = context(session)
    plain = documents.render_docx(mts.letter_path("en"), ctx, tmp_path / "a.docx")
    style = letter_style.Style(
        paper="A4",
        margin_top_mm=20,
        margin_left_mm=25,
        font="Tahoma",
        font_size_pt=14,
        line_spacing=1.8,
    )
    styled = documents.render_docx(
        mts.letter_path("en"), ctx, tmp_path / "b.docx", style
    )
    document = Document(str(styled))
    section = document.sections[0]
    assert section.page_width.mm == pytest.approx(210, abs=0.1)
    assert section.top_margin.mm == pytest.approx(20, abs=0.1)
    assert section.left_margin.mm == pytest.approx(25, abs=0.1)
    untouched = Document(str(plain)).sections[0].bottom_margin
    assert section.bottom_margin == untouched
    paragraph = body_paragraph(document)
    assert paragraph.paragraph_format.line_spacing == 1.8
    assert all(
        r.font.name == "Tahoma" and r.font.size == Pt(14) for r in paragraph.runs
    )
    # the header (the letterhead) is not touched
    for part in ("word/header1.xml", "word/footer1.xml"):
        with zipfile.ZipFile(plain) as z:
            if part in z.namelist():
                assert xml_of(styled, part) == xml_of(plain, part)
    assert {s.header.paragraphs[0].text for s in document.sections} == {
        "SAMPLE SUBCONTRACTOR LLC (fake letterhead)"
    }


def test_r3_only_the_letter_text_changes_font_not_the_rest(session, tmp_path):
    install_letters("en")
    ctx = context(session)
    plain = Document(
        str(documents.render_docx(mts.letter_path("en"), ctx, tmp_path / "a.docx"))
    )
    styled = Document(
        str(
            documents.render_docx(
                mts.letter_path("en"),
                ctx,
                tmp_path / "b.docx",
                letter_style.Style(font="Times New Roman", font_size_pt=16),
            )
        )
    )
    for before, after in zip(plain.paragraphs[:5], styled.paragraphs[:5], strict=True):
        assert before._p.xml == after._p.xml  # ref, date, to, subject, project
    assert styled.paragraphs[-1]._p.xml == plain.paragraphs[-1]._p.xml  # the stamp line


def test_r3_only_changed_fields_win(session, tmp_path):
    install_letters("en")
    ctx = context(session)
    plain = Document(
        str(documents.render_docx(mts.letter_path("en"), ctx, tmp_path / "a.docx"))
    )
    margin_only = Document(
        str(
            documents.render_docx(
                mts.letter_path("en"),
                ctx,
                tmp_path / "b.docx",
                letter_style.Style(margin_top_mm=10),
            )
        )
    )
    assert [p._p.xml for p in margin_only.paragraphs] == [
        p._p.xml for p in plain.paragraphs
    ]
    assert margin_only.sections[0].top_margin.mm == pytest.approx(10, abs=0.1)
    assert margin_only.sections[0].page_width == plain.sections[0].page_width


def test_r3_arabic_word_letter_stays_right_to_left_and_gets_a_complex_font(
    session, tmp_path
):
    install_letters("ar")
    ctx = context(session, "ar", "السيد المحترم،\n\nتحية طيبة")
    out = documents.render_docx(
        mts.letter_path("ar"),
        ctx,
        tmp_path / "b.docx",
        letter_style.Style(font="Tahoma", font_size_pt=13),
    )
    document = Document(str(out))
    paragraph = body_paragraph(document, "السيد المحترم")
    xml = paragraph._p.xml
    assert "<w:bidi" in xml and 'w:cs="Tahoma"' in xml and '<w:szCs w:val="26"' in xml


def test_r3_editor_sizes_survive_the_style_in_a_word_letter(session, tmp_path):
    install_letters("en")
    ctx = context(session) | {
        "body_html": rich_text.clean_html(
            '<p>Normal text</p><p><span style="font-size:18pt">Big text</span></p>'
        )
    }
    out = documents.render_docx(
        mts.letter_path("en"),
        ctx,
        tmp_path / "b.docx",
        letter_style.Style(font_size_pt=14),
    )
    document = Document(str(out))
    assert body_paragraph(document, "Normal text").runs[0].font.size == Pt(14)
    assert body_paragraph(document, "Big text").runs[0].font.size == Pt(18)


def test_r3_html_letter_gets_page_rules_and_a_styled_text_block(session, tmp_path):
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    style = letter_style.Style(
        paper="Letter",
        margin_top_mm=12,
        font="Calibri",
        font_size_pt=13,
        line_spacing=1.6,
    )
    out = documents.render_html(
        mts.letter_path("en"), context(session), tmp_path / "b.html", style
    )
    html = out.read_text(encoding="utf-8")
    assert "size: 215.9mm 279.4mm !important" in html
    assert "margin-top: 12mm !important" in html and "margin-left" not in html
    assert 'class="secretary-body"' in html
    assert "font-size:13pt;line-height:1.6" in html and "Carlito" in html
    assert "<h1>Letterhead</h1>" in html and 'content: "Footer line"' in html
    assert word_copy.html_page_box(html)[0] == pytest.approx((215.9, 279.4), abs=0.01)


def test_r3_arabic_html_letter_keeps_direction(session, tmp_path):
    mts.store_letter_template(
        "ar", HTML_LETTER.replace("<body>", '<body dir="rtl">').encode(), "html"
    )
    out = documents.render_html(
        mts.letter_path("ar"),
        context(session, "ar", "نص عربي"),
        tmp_path / "b.html",
        letter_style.Style(font="Tahoma", font_size_pt=12),
    )
    html = out.read_text(encoding="utf-8")
    assert '<body dir="rtl">' in html and "نص عربي" in html and "Tahoma" in html


def test_r3_editor_sizes_survive_the_style_in_an_html_letter(session, tmp_path):
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    ctx = context(session) | {
        "body_html": rich_text.clean_html(
            '<p>Normal</p><p><span style="font-size:18pt">Big</span></p>'
        )
    }
    out = documents.render_html(
        mts.letter_path("en"),
        ctx,
        tmp_path / "b.html",
        letter_style.Style(font_size_pt=14),
    )
    html = out.read_text(encoding="utf-8")
    assert "font-size:14pt" in html and "font-size:18pt" in html
    assert html.index("font-size:14pt") < html.index("font-size:18pt")


def test_r3_word_copy_of_a_styled_html_letter_follows_the_style(session, tmp_path):
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    style = letter_style.Style(
        paper="Letter",
        margin_left_mm=30,
        font="Tahoma",
        font_size_pt=14,
        line_spacing=1.5,
    )
    out = documents.render_html(
        mts.letter_path("en"), context(session), tmp_path / "b.html", style
    )
    document = Document(str(word_copy.make_word_copy(out, tmp_path / "c.docx")))
    section = document.sections[0]
    assert section.page_width.mm == pytest.approx(215.9, abs=0.1)
    assert section.left_margin.mm == pytest.approx(30, abs=0.1)
    paragraph = body_paragraph(document, "Dear Sir")
    assert paragraph.runs[0].font.name == "Tahoma"
    assert paragraph.runs[0].font.size == Pt(14)
    assert paragraph.paragraph_format.line_spacing == 1.5


def test_r3_reset_clears_page_and_text_but_keeps_the_stamp(session):
    install_letters("en")
    style = stamp_style(
        paper="A4", margin_top_mm=10, font="Arial", font_size_pt=11, line_spacing=1.2,
        stamp_position="centre",
    )  # fmt: skip
    letter_style.save_style(session, "en", style, mts.letter_path("en"))
    letter_style.reset_style(session, "en")
    loaded = letter_style.load_style(session, "en")
    assert not loaded.changes_page and not loaded.changes_text
    assert loaded.stamp_png and loaded.stamp_position == "centre"
    letter_style.reset_style(session, "ar")  # nothing saved: no error


# ---- word_copy: page and stamp parsing ----------------------------------------


def test_page_box_reads_size_longhands_and_the_last_rule_wins():
    css = (
        "{ size: A4; margin: 10mm; margin-top: 5mm; @bottom-center { margin: 1mm; } }"
        "{ size: letter landscape; margin-left: 30mm !important }"
    )
    size, margins = word_copy.page_box(css)
    assert size == pytest.approx((279.4, 215.9))
    assert margins["top"] == pytest.approx(5 * 72 / 25.4, abs=0.01)
    assert margins["left"] == pytest.approx(30 * 72 / 25.4, abs=0.01)
    assert margins["right"] == pytest.approx(10 * 72 / 25.4, abs=0.01)
    assert word_copy.page_box("{ size: 100mm 200mm }")[0] == pytest.approx(
        (100, 200), abs=0.01
    )
    assert word_copy.page_box("") == (None, {})


def test_an_old_html_letter_without_style_is_converted_as_before(tmp_path):
    out = word_copy.html_to_docx(HTML_LETTER.replace("{{ ref }}", "R1").replace(
        "{{ body }}", "Text"), tmp_path / "a.docx")  # fmt: skip
    document = Document(str(out))
    assert document.sections[0].page_width.mm == pytest.approx(210, abs=0.1)
    assert document.sections[0].left_margin.mm == pytest.approx(20, abs=0.1)
    assert not anchors(out)


# ---- R4 existing letters stay as they were -------------------------------------


def test_r4_fresh_database_renders_exactly_as_before(session, tmp_path):
    install_letters("en")
    style = letter_style.load_style(session, "en")
    assert style == letter_style.NO_STYLE
    ctx = context(session)
    a = documents.render_docx(mts.letter_path("en"), ctx, tmp_path / "a.docx")
    b = documents.render_docx(mts.letter_path("en"), ctx, tmp_path / "b.docx", style)
    assert xml_of(a) == xml_of(b)
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    one = documents.render_html(mts.letter_path("en"), ctx, tmp_path / "a.html")
    two = documents.render_html(mts.letter_path("en"), ctx, tmp_path / "b.html", style)
    assert one.read_bytes() == two.read_bytes()


def test_r4_a_sent_letter_does_not_change_when_the_style_changes(
    session, smtp_server, monkeypatch
):
    from secretary.services import archive, directory, sending
    from secretary.ui.common import word_bytes

    monkeypatch.setattr(documents, "word_available", lambda: False)
    fake_pdf_engine(monkeypatch)
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, client, "Tower", "R18")
    authority = directory.create_authority(session, "SEWA", "PO Box 1")
    contact = directory.create_contact(session, authority, "Planner", "Sam", "")
    mt = mts.create_message_type(session, "NOC", "en")
    mts.update_template_texts(
        session, mt.templates[0], "NOC", "Dear {{ contact.name }}"
    )
    session.commit()

    def make():
        draft = sending.Draft(
            client=client, project=project, message_type=mt, language="en",
            authority=authority, contacts=[contact], date=TODAY, send_email=False,
        )  # fmt: skip
        return sending.send(session, draft, allow_duplicate=True)

    first = make()
    source = archive.absolute(first.docx_file)
    before = (source.read_bytes(), archive.absolute(first.pdf_file).read_bytes())
    word_before = word_document_xml(word_bytes(source))
    letter_style.save_style(
        session,
        "en",
        stamp_style(paper="Letter", font="Tahoma", font_size_pt=15),
        mts.letter_path("en"),
    )
    session.commit()
    assert (
        source.read_bytes(),
        archive.absolute(first.pdf_file).read_bytes(),
    ) == before
    assert word_document_xml(word_bytes(source)) == word_before
    second = make()  # the next letter carries the style, and refs go on counting
    assert (first.ref, second.ref) == ("SRM/R18/001", "SRM/R18/002")
    assert "secretary-stamp" in archive.absolute(second.docx_file).read_text("utf-8")
    assert "secretary-stamp" not in source.read_text("utf-8")


def test_r4_a_stamp_that_no_longer_fits_stops_before_a_ref_is_used(
    session, monkeypatch
):
    from secretary.services import directory, sending

    monkeypatch.setattr(documents, "word_available", lambda: False)
    fake_pdf_engine(monkeypatch)
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    letter_style.save_style(session, "en", stamp_style(), mts.letter_path("en"))
    session.commit()
    client = directory.create_client(session, "Acme")
    project = directory.create_project(session, client, "Tower", "R18")
    mt = mts.create_message_type(session, "NOC", "en")
    mts.update_template_texts(session, mt.templates[0], "NOC", "Text")
    session.commit()
    style = session.get(LetterStyle, "en")
    style.stamp_width_mm = 500  # saved by hand, behind the service's back
    session.commit()
    draft = sending.Draft(
        client=client, project=project, message_type=mt, language="en",
        contacts=[], date=TODAY, send_email=False,
    )  # fmt: skip
    with pytest.raises(documents.RenderError, match="outside the page"):
        sending.send(session, draft)
    assert sending.suggested_ref(session, draft) == "SRM/R18/001"


def test_r4_migration_0010_adds_an_empty_table_and_keeps_documents(tmp_path):
    from alembic import command
    from sqlalchemy import text
    from test_migrations import _old_database

    from secretary.db.session import alembic_config

    engine = make_engine(tmp_path / "old.db")
    _old_database(engine)
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM letter_style")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM document")).scalar() == 1
    engine.dispose()


# ---- R5 preview ----------------------------------------------------------------


def test_r5_preview_uses_unsaved_values_and_stores_nothing(session, tmp_path):
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    files, note = mts.render_style_preview(
        session, "en", stamp_style(margin_top_mm=33), tmp_path
    )
    html = files.docx_path.read_text(encoding="utf-8")
    assert "margin-top: 33mm" in html and "secretary-stamp" in html
    assert "made-up text" in html  # the fake sample text
    assert "HTML engine" in note
    assert session.scalar(select(func.count()).select_from(LetterStyle)) == 0
    assert not letter_style.has_app_stamp("en")


def test_r5_preview_without_a_template_says_to_upload_it_first(session, tmp_path):
    with pytest.raises(documents.RenderError, match="Upload the English letter"):
        mts.render_style_preview(session, "en", letter_style.Style(), tmp_path)


def test_r5_preview_refuses_a_bad_style_before_anything_else(session, tmp_path):
    with pytest.raises(ValueError, match="Font size"):
        mts.render_style_preview(
            session, "en", letter_style.Style(font_size_pt=99), tmp_path
        )


def test_r5_arabic_preview_uses_arabic_sample_text(session, tmp_path):
    mts.store_letter_template("ar", HTML_LETTER.encode(), "html")
    files, _ = mts.render_style_preview(
        session, "ar", letter_style.Style(font="Tahoma"), tmp_path
    )
    assert "تحية طيبة" in files.docx_path.read_text(encoding="utf-8")


def test_r6_a_word_letter_without_word_has_no_preview_only_a_message(
    session, tmp_path, monkeypatch
):
    install_letters("en")
    monkeypatch.setattr(documents, "word_available", lambda: False)
    with pytest.raises(documents.RenderError, match="Word is not installed"):
        mts.render_style_preview(session, "en", letter_style.Style(), tmp_path)


# ---- the pages -----------------------------------------------------------------


def settings_page(**timeout) -> AppTest:
    return AppTest.from_file(str(PAGES / "settings.py"), default_timeout=60).run()


def stored_style(language="en"):
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            return s.get(LetterStyle, language)
    finally:
        engine.dispose()


def test_ui_r1_settings_and_message_types_show_the_same_table():
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        mts.create_message_type(s, "NOC", "en")
    engine.dispose()
    for name, key in (("settings", "settings_vars"), ("message_types", "mt_vars")):
        at = AppTest.from_file(str(PAGES / f"{name}.py"), default_timeout=60).run()
        assert not at.exception
        assert "{{ authority.address }}" in str(at.dataframe[-1].value)
        assert any(b.label == "Download as Excel" for b in at.get("download_button"))
        at.text_input(key=f"{key}_search").set_value("zzz").run()
        assert any("No variable matches" in i.value for i in at.info)


def test_ui_r1_settings_shows_the_template_report():
    mts.store_letter_template("en", b"<p>{{ foo }}</p>", "html")
    at = settings_page()
    assert not at.exception
    text = " ".join(c.value for c in at.caption)
    assert "Uses:" in text and "foo" in text
    warnings = " ".join(w.value for w in at.warning)
    assert "Unknown placeholders: foo" in warnings
    assert "no `{{ body }}`" in warnings and "no `{{ ref }}`" in warnings


def test_ui_r6_download_the_current_template_gives_the_stored_file():
    assert not any(
        b.label == "Download the current template"
        for b in settings_page().get("download_button")
    )
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    install_letters("ar")
    at = settings_page()
    labels = [b.label for b in at.get("download_button")]
    assert labels.count("Download the current template") == 2
    assert mts.letter_path("en").read_bytes() == HTML_LETTER.encode()


def test_ui_r3_a_bad_margin_shows_the_error_and_saves_nothing():
    install_letters("en")
    at = settings_page()
    at.number_input(key="style_margin_top_en_0").set_value(70)
    at.button(key="style_save_btn_en").click().run()
    assert any("Top margin must be between 0 and 60" in e.value for e in at.error)
    assert stored_style() is None


def test_ui_r3_save_then_reset():
    install_letters("en")
    at = settings_page()
    at.number_input(key="style_margin_top_en_0").set_value(20)
    at.selectbox(key="style_font_en_0").set_value("Tahoma")
    at.button(key="style_save_btn_en").click().run()
    assert not at.exception
    row = stored_style()
    assert row.margin_top_mm == 20 and row.font == "Tahoma"
    assert any("letter style saved" in s.value for s in at.success)
    at.button(key="style_reset_en").click().run()
    row = stored_style()
    assert row.margin_top_mm is None and row.font is None


def test_ui_r5_preview_keeps_the_values_unsaved(monkeypatch):
    fake_pdf_engine(monkeypatch)
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    at = settings_page()
    at.number_input(key="style_margin_top_en_0").set_value(33)
    at.button(key="style_preview_btn_en").click().run()
    assert not at.exception
    pdf, _error, _word, note, new_stamp = at.session_state["style_preview_en"]
    assert pdf == b"%PDF-1.4 x" and "HTML engine" in note and new_stamp is None
    assert any("nothing is saved until you press Save" in c.value for c in at.caption)
    assert stored_style() is None


def test_ui_r5_preview_without_a_template_says_so():
    at = settings_page()
    at.button(key="style_preview_btn_en").click().run()
    assert any("Upload the English letter template first" in e.value for e in at.error)


def test_ui_r2_a_stored_stamp_is_shown_and_can_be_removed(session):
    install_letters("en")
    letter_style.save_style(session, "en", stamp_style(), mts.letter_path("en"))
    session.commit()
    at = settings_page()
    assert any("Current stamp" in i.captions for i in at.image)
    at.button(key="stamp_remove_en").click().run()
    assert not at.exception and not letter_style.has_app_stamp("en")
    assert not any(b.key == "stamp_remove_en" for b in at.button)


def test_ui_r2_the_template_stamp_switch_warning_depends_on_the_app_stamp(session):
    mts.store_letter_template("en", b"{{ body }} {% if official %}S{% endif %}", "html")
    letter_style.save_style(session, "en", stamp_style(), mts.letter_path("en"))
    session.commit()
    warnings = " ".join(w.value for w in settings_page().warning)
    assert "letters will show two stamps" in warnings


def test_ui_r2_send_page_hides_the_switch_caption_with_an_app_stamp():
    from secretary.services import directory

    mts.store_letter_template("en", b"<div>{{ body }}</div>", "html")
    engine = make_engine()
    init_db(engine)
    with session_scope(engine) as s:
        client = directory.create_client(s, "Acme")
        directory.create_project(s, client, "Tower", "R18")
        authority = directory.create_authority(s, "SEWA", "PO Box 1")
        directory.create_contact(s, authority, "Planner", "Sam", "sam@x.com")
        mt = mts.create_message_type(s, "NOC", "en")
        mts.update_template_texts(s, mt.templates[0], "NOC", "Text")
        letter_style.save_style(s, "en", stamp_style(), mts.letter_path("en"))
        letter_style.remove_stamp("en")  # no app stamp yet
    engine.dispose()

    def captions() -> str:
        at = AppTest.from_file(str(PAGES / "send.py"), default_timeout=60).run()
        at.selectbox(key="send_authority").select(1).run()
        assert not at.exception
        return " ".join(c.value for c in at.caption)

    assert "no stamp switch" in captions()
    engine = make_engine()
    with session_scope(engine) as s:
        letter_style.save_style(s, "en", stamp_style(), mts.letter_path("en"))
    engine.dispose()
    assert "no stamp switch" not in captions()


# ---- acceptance additions (QA) -------------------------------------------------


def _download_buttons(at, label):
    return [b for b in at.get("download_button") if b.proto.label == label]


def test_r6_download_gives_exactly_the_stored_file_with_a_sensible_name():
    install_letters("en")
    mts.store_letter_template("ar", HTML_LETTER.encode(), "html")
    at = settings_page()
    buttons = _download_buttons(at, "Download the current template")
    assert len(buttons) == 2
    assert mts.letter_path("en").suffix == ".docx"
    assert mts.letter_path("en").name == "letter_en.docx"
    assert mts.letter_path("ar").name == "letter_ar.html"
    assert mts.letter_path("ar").read_bytes() == HTML_LETTER.encode()


def test_r6_uploading_the_edited_file_replaces_the_stored_one():
    mts.store_letter_template("en", HTML_LETTER.encode(), "html")
    edited = HTML_LETTER.replace("Letterhead", "Edited head").encode()
    at = settings_page()
    at.get("file_uploader")[0].upload("edited.html", edited, "text/html")
    at.run()
    at.button(key="letter_use_en").click().run()
    assert not at.exception
    assert mts.letter_path("en").read_bytes() == edited


def test_r6_word_template_without_word_says_so_and_offers_download(monkeypatch):
    install_letters("en")
    monkeypatch.setattr(documents, "word_available", lambda: False)
    at = settings_page()
    at.button(key="style_preview_btn_en").click().run()
    assert any("Word is not installed" in e.value for e in at.error)
    assert _download_buttons(at, "Download the current template")


def test_ui_r2_uploading_a_non_image_shows_an_error_and_saves_nothing():
    install_letters("en")
    at = settings_page()
    stamp = next(u for u in at.get("file_uploader") if "Stamp image" in u.proto.label)
    stamp.upload("stamp.png", b"not an image", "image/png")
    at.button(key="style_save_btn_en").click().run()
    assert any("PNG or JPG" in e.value for e in at.error)
    assert stored_style() is None and not letter_style.has_app_stamp("en")


def test_ui_r2_uploading_a_stamp_and_saving_stores_it():
    install_letters("en")
    at = settings_page()
    stamp = next(u for u in at.get("file_uploader") if "Stamp image" in u.proto.label)
    stamp.upload("stamp.png", png(), "image/png")
    at.number_input(key="stamp_w_en_0").set_value(40)
    at.button(key="style_save_btn_en").click().run()
    assert not at.exception
    assert letter_style.has_app_stamp("en")


def test_ui_r2_a_stamp_outside_the_page_is_refused_in_the_page():
    install_letters("en")
    at = settings_page()
    stamp = next(u for u in at.get("file_uploader") if "Stamp image" in u.proto.label)
    stamp.upload("stamp.png", png(), "image/png")
    at.number_input(key="stamp_w_en_0").set_value(400)
    at.button(key="style_save_btn_en").click().run()
    assert any("outside the page" in e.value for e in at.error)
    assert not letter_style.has_app_stamp("en")


def test_r1_search_matches_by_name_on_the_reference_rows():
    rows = variables.reference_rows([])
    hits = variables.search(rows, "due_date")
    assert hits and all("due_date" in r["Variable"] for r in hits)


# ---- review fixes --------------------------------------------------------------


def test_html_text_style_beats_a_template_paragraph_rule(session, tmp_path):
    mts.store_letter_template(
        "en",
        b"<html><head><style>p { font-size: 10pt; line-height: 1.0 }</style></head>"
        b"<body><div>{{ body }}</div></body></html>",
        "html",
    )
    ctx = context(session)
    ctx["body_html"] = rich_text.clean_html("<p>Edited paragraph</p>")
    style = letter_style.Style(font_size_pt=16, line_spacing=2.0)
    out = documents.render_html(mts.letter_path("en"), ctx, tmp_path / "b.html", style)
    html = out.read_text(encoding="utf-8")
    assert html.index("p { font-size: 10pt") < html.index(".secretary-body p")
    assert ".secretary-body p, .secretary-body li" in html
    assert "font-size:16pt;line-height:2" in html
    docx = Document(str(word_copy.make_word_copy(out, tmp_path / "b.docx")))
    paragraph = body_paragraph(docx, "Edited paragraph")
    assert paragraph.runs[0].font.size == Pt(16)
    assert paragraph.paragraph_format.line_spacing == 2.0


def test_edited_text_in_a_paragraph_template_stays_inside_the_styled_block(
    session, tmp_path
):
    mts.store_letter_template(
        "en", b"<html><body><p>{{ body }}</p></body></html>", "html"
    )
    ctx = context(session)
    ctx["body_html"] = rich_text.clean_html("<p>Edited paragraph</p>")
    out = documents.render_html(
        mts.letter_path("en"),
        ctx,
        tmp_path / "b.html",
        letter_style.Style(font_size_pt=16),
    )
    from lxml import html as lxml_html

    root = lxml_html.document_fromstring(out.read_text(encoding="utf-8"))
    assert root.xpath(
        "//div[@class='secretary-body']//p[contains(., 'Edited paragraph')]"
    )


def test_word_text_style_leaves_a_shared_paragraph_alone(tmp_path):
    path = tmp_path / "b.docx"
    document = Document()
    document.add_paragraph(f"To: {word_copy.BODY_MARKER}!")
    document.add_paragraph(word_copy.BODY_MARKER)
    document.save(str(path))
    word_copy.fill_rich_body(path, "<p>Edited</p>", "plain", "Tahoma", 18, 1.5)
    shared, alone = Document(str(path)).paragraphs[:2]
    assert shared.text == "To: plain!"
    assert all(r._r.rPr is None for r in shared.runs)
    assert shared.paragraph_format.line_spacing is None
    assert alone.text == "Edited" and alone.runs[0].font.size == Pt(18)


def test_a_corrupt_stamp_file_can_still_be_removed(session):
    install_letters("en")
    letter_style.stamp_path("en").write_bytes(b"not an image")
    at = settings_page()
    assert any("cannot be read" in e.value for e in at.error)
    at.button(key="stamp_remove_en").click().run()
    assert not at.exception and not letter_style.has_app_stamp("en")


def test_a_bad_stamp_upload_keeps_reset_and_remove(session):
    install_letters("en")
    letter_style.save_style(session, "en", stamp_style(), mts.letter_path("en"))
    session.commit()
    at = settings_page()
    stamp = next(u for u in at.get("file_uploader") if "Stamp image" in u.proto.label)
    stamp.upload("stamp.png", b"nope", "image/png")
    at.button(key="style_save_btn_en").click().run()
    assert any("PNG or JPG" in e.value for e in at.error)
    assert {"style_reset_en", "stamp_remove_en"} <= {b.key for b in at.button}
