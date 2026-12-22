import datetime as dt
from pathlib import Path

import pytest
from docx import Document

from secretary.db.models import Authority, Client, Contact, Project
from secretary.services import documents
from secretary.services.documents import RenderError

SAMPLES = Path(__file__).parent.parent / "examples" / "templates"


def _context(**overrides):
    client = Client(name="Acme Co", abbreviation="ACME", address="Dubai, UAE")
    project = Project(
        name="Marina Tower",
        code="MT-01",
        notes="",
        custom_values={"po_number": "PO-9"},
    )
    authority = Authority(name="SEWA", address="PO Box 1\nSharjah")
    contacts = [Contact(title="Plan Drawer", name="Sam Carter", email="sam@a.com")]
    params = {}
    context = documents.build_context(
        client,
        project,
        contacts,
        dt.date(2026, 12, 4),
        "NOC-0001",
        "NOC for Marina Tower",
        "Please find the NOC attached.\nCabling and testing",
        params,
        authority=authority,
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


def test_context_has_the_authority_and_contact_fields():
    ctx = _context()
    assert ctx["authority"] == {"name": "SEWA", "address": "PO Box 1\nSharjah"}
    assert ctx["contact"] == {
        "name": "Sam Carter",
        "title": "Plan Drawer",
        "email": "sam@a.com",
        "role": "Plan Drawer",  # the old name of title
    }
    assert ctx["contacts"] == [ctx["contact"]]
    assert ctx["recipient"] == "Plan Drawer – Sam Carter\nSEWA\nPO Box 1\nSharjah"


def test_context_with_two_contacts_uses_the_first_as_contact():
    first = Contact(title="Chief", name="", email="")
    second = Contact(title="Clerk", name="Ann", email="a@x.com")
    ctx = documents.build_context(
        None, Project(name="P", code="C", notes="", custom_values={}),
        [first, second], dt.date(2026, 1, 1), "R", "", "", {},
    )  # fmt: skip
    assert ctx["contact"]["title"] == "Chief"
    assert [c["title"] for c in ctx["contacts"]] == ["Chief", "Clerk"]
    text = "{% for c in contacts %}{{ c.title }};{% endfor %}"
    assert documents.render_text(text, ctx) == "Chief;Clerk;"


def test_nothing_chosen_gives_empty_values_not_errors():
    project = Project(name="P", code="C", notes="", custom_values={})
    ctx = documents.build_context(
        None, project, [], dt.date(2026, 1, 1), "R", "", "", {}
    )
    fields = "{{ authority.name }}{{ authority.address }}{{ contact.name }}"
    fields += "{{ contact.title }}{{ contact.email }}{{ contact.role }}{{ recipient }}"
    assert documents.render_text(fields, ctx) == ""


def test_recipient_block_leaves_out_empty_parts():
    drawer = Contact(title="Plan Drawer", name="", email="")
    assert documents.recipient_block(Authority(name="SEWA", address=""), drawer) == (
        "Plan Drawer\nSEWA"
    )
    assert documents.recipient_block(Authority(name="SEWA", address="x"), None) == (
        "SEWA\nx"
    )
    assert documents.recipient_block(None, None) == ""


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
        SAMPLES / "letter_en.docx", _context(), tmp_path / "o.docx"
    )
    text = _text(out)
    assert "Ref: NOC-0001" in text
    assert "To: Plan Drawer – Sam Carter\nSEWA\nPO Box 1\nSharjah" in text
    assert "Please find the NOC attached." in text
    assert "Cabling and testing" in text
    assert "{{" not in text


def test_render_arabic_docx_keeps_arabic_and_rtl(tmp_path):
    ctx = _context(subject="إشعار عدم ممانعة", body="مرحبا بكم")
    ctx["authority"] = {"name": "هيئة الكهرباء", "address": "دبي"}
    ctx["recipient"] = "المهندس\nهيئة الكهرباء\nدبي"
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
    ctx["recipient"] = 'Smith & Sons <Ltd> "x"'
    out = documents.render_docx(SAMPLES / "letter_en.docx", ctx, tmp_path / "o.docx")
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
