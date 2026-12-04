import datetime as dt
from pathlib import Path

import pytest
from docx import Document

from secretary.db.models import Client, Contact, Project
from secretary.services import documents
from secretary.services.documents import RenderError

SAMPLES = Path(__file__).parent.parent / "examples" / "templates"


def _context(**overrides):
    client = Client(name="Acme Co", abbreviation="ACME")
    project = Project(
        name="Marina Tower",
        code="MT-01",
        notes="",
        custom_values={"po_number": "PO-9"},
    )
    contacts = [Contact(name="Sam Carter", email="sam@a.com", role="Engineer")]
    params = {"work_description": "Cabling\nTesting", "valid_until": "2026-12-31"}
    context = documents.build_context(
        client,
        project,
        contacts,
        dt.date(2026, 12, 4),
        "NOC-0001",
        "NOC for Marina Tower",
        "Please find the NOC attached.",
        params,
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
    assert ctx["contact"]["name"] == "Sam Carter"


def test_render_text_ok_and_strict():
    ctx = _context()
    assert documents.render_text("Hi {{ contact.name }} re {{ ref }}", ctx) == (
        "Hi Sam Carter re NOC-0001"
    )
    with pytest.raises(RenderError, match="Unknown placeholder"):
        documents.render_text("Hi {{ nope }}", ctx)
    with pytest.raises(RenderError, match="syntax"):
        documents.render_text("Hi {{ ", ctx)


def test_render_english_docx(tmp_path):
    out = documents.render_docx(
        SAMPLES / "sample_noc_en.docx", _context(), tmp_path / "o.docx"
    )
    text = _text(out)
    assert "Ref: NOC-0001" in text
    assert "To: Sam Carter, Engineer" in text
    assert "Please find the NOC attached." in text
    assert "Cabling" in text and "Testing" in text  # line break kept
    assert "{{" not in text


def test_render_arabic_docx_keeps_arabic_and_rtl(tmp_path):
    ctx = _context(subject="إشعار عدم ممانعة", body="مرحبا بكم")
    ctx["client"] = {"name": "شركة الخليج", "abbreviation": "GULF"}
    out = documents.render_docx(
        SAMPLES / "sample_noc_ar.docx", ctx, tmp_path / "o.docx"
    )
    text = _text(out)
    assert "المرجع: NOC-0001" in text
    assert "إشعار عدم ممانعة" in text
    assert "شركة الخليج" in text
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
    del ctx["work_description"]
    with pytest.raises(RenderError, match="work_description"):
        documents.render_docx(SAMPLES / "sample_noc_en.docx", ctx, tmp_path / "o.docx")


def test_docx_variables():
    assert {"ref", "project", "client"} <= documents.docx_variables(
        SAMPLES / "sample_noc_en.docx"
    )


@pytest.mark.skipif(
    not documents.word_available(), reason="Microsoft Word not installed"
)
@pytest.mark.parametrize("name", ["sample_noc_en.docx", "sample_noc_ar.docx"])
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
    ctx["client"]["name"] = 'Smith & Sons <Ltd> "x"'
    out = documents.render_docx(
        SAMPLES / "sample_noc_en.docx", ctx, tmp_path / "o.docx"
    )
    assert 'Smith & Sons <Ltd> "x"' in _text(out)


def test_project_field_cannot_hide_builtin_name():
    project = Project(name="Real", code="C", notes="", custom_values={"name": "Fake"})
    ctx = documents.build_context(
        Client(name="A"), project, [], dt.date(2026, 1, 1), "R", "", "", {}
    )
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
