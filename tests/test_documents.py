import datetime as dt
from pathlib import Path

import pytest
from docx import Document

from secretary.db.models import Project, Recipient
from secretary.services import documents
from secretary.services.documents import RenderError

SAMPLES = Path(__file__).parent.parent / "examples" / "templates"


def _context(**overrides):
    project = Project(
        name="Marina Tower",
        code="MT-01",
        notes="",
        client_name="Acme Co",
        custom_values={"po_number": "PO-9"},
    )
    recipient = Recipient(name="SEWA", address="PO Box 1\nSharjah")
    context = documents.build_context(
        project,
        recipient,
        dt.date(2026, 12, 4),
        "NOC-0001",
        "NOC for Marina Tower",
        "Please find the NOC attached.\nCabling and testing",
        {},
    )
    context.update(overrides)
    return context


def _text(path) -> str:
    doc = Document(str(path))
    return "\n".join(p.text for p in doc.paragraphs)


def test_context_dates_and_project_fields():
    ctx = _context()
    assert ctx["date"] == "04/12/2026"
    assert ctx["date_long"] == "4 December 2026"
    assert ctx["date_iso"] == "2026-12-04"
    assert ctx["project"]["po_number"] == "PO-9"
    assert ctx["project"]["client"] == "Acme Co"
    assert "client" not in ctx


def test_context_has_the_recipient_fields_and_the_authority_alias():
    ctx = _context()
    assert ctx["recipient"] is ctx["authority"]
    assert ctx["recipient"].name == "SEWA"
    assert ctx["recipient"].address == "PO Box 1\nSharjah"
    assert str(ctx["recipient"]) == "SEWA\nPO Box 1\nSharjah"
    assert "contact" not in ctx
    assert "contacts" not in ctx


def test_recipient_fields_print_as_a_block_or_as_parts():
    ctx = _context()
    text = "{{ recipient }}|{{ recipient.name }}|{{ recipient.address }}"
    assert (
        documents.render_text(text, ctx)
        == "SEWA\nPO Box 1\nSharjah|SEWA|PO Box 1\nSharjah"
    )
    old = "{{ authority.name }}|{{ authority.address }}"
    assert documents.render_text(old, ctx) == "SEWA|PO Box 1\nSharjah"


def test_block_leaves_out_empty_parts():
    ctx = _context()
    ctx["recipient"] = documents.RecipientFields("SEWA", "")
    assert documents.render_text("{{ recipient }}", ctx) == "SEWA"
    ctx["recipient"] = documents.RecipientFields("", "x")
    assert documents.render_text("{{ recipient }}", ctx) == "x"


def test_no_recipient_gives_empty_values_not_errors():
    project = Project(name="P", code="C", notes="", custom_values={})
    ctx = documents.build_context(project, None, dt.date(2026, 1, 1), "R", "", "", {})
    fields = "{{ recipient }}{{ recipient.name }}{{ recipient.address }}"
    fields += "{{ authority }}{{ authority.name }}{{ authority.address }}"
    assert documents.render_text(fields, ctx) == ""
    text = "{% if recipient %}to {{ recipient.name }}{% else %}nobody{% endif %}"
    assert documents.render_text(text, ctx) == "nobody"
    assert documents.render_text(text, _context()) == "to SEWA"


@pytest.mark.parametrize(
    "expression",
    [
        "{{ contact.name }}",
        "{{ contacts }}",
        "{{ recipient.title }}",
        "{{ recipient.email }}",
    ],
)
def test_contact_fields_and_unknown_recipient_parts_stop_with_a_message(expression):
    with pytest.raises(RenderError, match="Unknown placeholder"):
        documents.render_text(expression, _context())


def test_render_text_ok_and_strict():
    ctx = _context()
    assert documents.render_text("Hi {{ recipient.name }} re {{ ref }}", ctx) == (
        "Hi SEWA re NOC-0001"
    )
    with pytest.raises(RenderError, match="Unknown placeholder"):
        documents.render_text("Hi {{ nope }}", ctx)
    with pytest.raises(RenderError, match="syntax"):
        documents.render_text("Hi {{ ", ctx)


def test_render_english_docx(tmp_path):
    out = documents.render_docx(
        SAMPLES / "letter_en.docx", _context(), tmp_path / "o.docx"
    )
    text = _text(out)
    assert "Ref: NOC-0001" in text
    assert "To: SEWA\nPO Box 1\nSharjah" in text
    assert "Please find the NOC attached." in text
    assert "Cabling and testing" in text
    assert "{{" not in text


def test_render_arabic_docx_keeps_arabic_and_rtl(tmp_path):
    ctx = _context(subject="إشعار عدم ممانعة", body="مرحبا بكم")
    ctx["recipient"] = documents.RecipientFields("هيئة الكهرباء", "دبي")
    out = documents.render_docx(SAMPLES / "letter_ar.docx", ctx, tmp_path / "o.docx")
    text = _text(out)
    assert "المرجع: NOC-0001" in text
    assert "إشعار عدم ممانعة" in text
    assert "هيئة الكهرباء" in text
    assert "{{" not in text
    # paragraphs stay right-to-left after rendering
    assert all(
        p._p.pPr.find(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}bidi"
        )
        is not None
        for p in Document(str(out)).paragraphs
        if p.text
    )


def test_missing_value_in_docx_is_a_clear_error(tmp_path):
    ctx = _context()
    del ctx["ref"]
    with pytest.raises(RenderError, match="ref"):
        documents.render_docx(SAMPLES / "letter_en.docx", ctx, tmp_path / "o.docx")


def test_docx_variables():
    assert {"ref", "project", "recipient"} <= documents.docx_variables(
        SAMPLES / "letter_en.docx"
    )


@pytest.mark.skipif(
    not documents.word_available(), reason="Microsoft Word not installed"
)
@pytest.mark.parametrize("name", ["letter_en.docx", "letter_ar.docx"])
def test_pdf_conversion_with_word(tmp_path, name):
    docx = documents.render_docx(SAMPLES / name, _context(), tmp_path / "o.docx")
    pdf = documents.convert_to_pdf(docx, tmp_path / "o.pdf")
    assert pdf.read_bytes().startswith(b"%PDF")


def test_pdf_conversion_without_word_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "word_available", lambda: False)
    with pytest.raises(RenderError, match="Microsoft Word is required"):
        documents.convert_to_pdf(tmp_path / "a.docx", tmp_path / "a.pdf")


def test_special_characters_survive_in_word_output(tmp_path):
    ctx = _context()
    ctx["recipient"] = documents.RecipientFields('Smith & Sons <Ltd> "x"', "PO Box 1")
    out = documents.render_docx(SAMPLES / "letter_en.docx", ctx, tmp_path / "o.docx")
    assert 'Smith & Sons <Ltd> "x"\nPO Box 1' in _text(out)


def test_a_word_letter_does_not_leave_escaping_on_in_text_rendering(tmp_path):
    ctx = _context()
    ctx["recipient"] = documents.RecipientFields("A & B", "")
    documents.render_docx(SAMPLES / "letter_en.docx", ctx, tmp_path / "o.docx")
    assert documents.render_text("{{ recipient.name }}", ctx) == "A & B"
    assert documents.render_subject("To {{ recipient.name }}", ctx) == "To A & B"


def test_word_letter_keeps_address_lines_for_the_alias_and_the_part(tmp_path):
    template = tmp_path / "t.docx"
    doc = Document()
    doc.add_paragraph("{{ recipient.address }}|{{ authority.address }}")
    doc.save(str(template))
    out = documents.render_docx(template, _context(), tmp_path / "o.docx")
    assert _text(out) == "PO Box 1\nSharjah|PO Box 1\nSharjah"


def test_html_letter_separates_the_block_and_the_address_by_line_breaks(tmp_path):
    template = tmp_path / "t.html"
    template.write_text(
        "<p>{{ recipient }}</p><p>{{ recipient.address }}</p>"
        "<p>{{ authority.address }}</p><p>{{ recipient.name }}</p>",
        encoding="utf-8",
    )
    ctx = _context()
    ctx["recipient"] = ctx["authority"] = documents.RecipientFields("A & B", "L1\nL2")
    out = documents.render_html(template, ctx, tmp_path / "o.html")
    html = out.read_text(encoding="utf-8")
    assert "<p>A &amp; B<br>L1<br>L2</p>" in html
    assert html.count("<p>L1<br>L2</p>") == 2
    assert "<p>A &amp; B</p>" in html


def test_html_letter_without_recipient_prints_nothing(tmp_path):
    template = tmp_path / "t.html"
    template.write_text("<p>{{ recipient }}|{{ recipient.name }}</p>", encoding="utf-8")
    ctx = _context()
    ctx["recipient"] = documents.RecipientFields()
    out = documents.render_html(template, ctx, tmp_path / "o.html")
    assert "<p>|</p>" in out.read_text(encoding="utf-8")


def test_project_field_cannot_hide_builtin_name():
    project = Project(name="Real", code="C", notes="", custom_values={"name": "Fake"})
    ctx = documents.build_context(project, None, dt.date(2026, 1, 1), "R", "", "", {})
    assert ctx["project"]["name"] == "Real"


@pytest.mark.parametrize("expression", ["{{ 1/0 }}", "{{ 'a'.__class__ }}"])
def test_failing_or_blocked_expressions_are_render_errors(expression, tmp_path):
    with pytest.raises(RenderError):
        documents.render_text(expression, _context())


def test_unreadable_word_file_is_a_render_error(tmp_path):
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"nope")
    with pytest.raises(RenderError, match="could not be read"):
        documents.docx_variables(bad)
    with pytest.raises(RenderError):
        documents.render_docx(bad, _context(), tmp_path / "o.docx")


def test_subject_is_collapsed_to_one_line():
    ctx = _context(work="line one\r\nBcc: evil@x.com")
    assert documents.render_subject("S {{ work }}", ctx) == "S line one Bcc: evil@x.com"


def test_hung_word_is_given_up_on(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(documents, "word_available", lambda: True)
    monkeypatch.setattr(documents, "_convert", lambda *_: time.sleep(2))
    with pytest.raises(RenderError, match="did not respond"):
        documents.convert_to_pdf(tmp_path / "a.docx", tmp_path / "a.pdf", timeout=0.2)


def test_stale_pdf_is_removed_before_conversion(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "word_available", lambda: True)
    monkeypatch.setattr(documents, "_convert", lambda *_: None)  # produces nothing
    old = tmp_path / "a.pdf"
    old.write_bytes(b"old")
    with pytest.raises(RenderError, match="did not produce"):
        documents.convert_to_pdf(tmp_path / "a.docx", old)


def test_word_pids_only_reads_winword_lines(monkeypatch):
    class Result:
        stdout = (
            "INFO: No tasks are running, with these criteria.\n"
            '"WINWORD.EXE","1234","Console","1","50,000 K"\n'
            '"OTHER.EXE","99","Console","1","1 K"\n'
        )

    monkeypatch.setattr(documents.subprocess, "run", lambda *a, **k: Result())
    assert documents._word_pids() == {1234}


def test_long_date_arabic_and_english():
    from secretary.services.documents import long_date

    assert long_date(dt.date(2026, 12, 4)) == "4 December 2026"
    assert long_date(dt.date(2026, 1, 9), "ar") == "9 يناير 2026"
