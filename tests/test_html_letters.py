"""HTML letters: filled like Word ones, converted to PDF without Word."""

import pytest
from conftest import install_letters

from secretary.services import documents
from secretary.services import message_types as mts

LETTER = (
    "<html><body dir='rtl'><p>{{ ref }} {{ project.client }}</p>"
    "<h1>{{ subject }}</h1><div>{{ body }}</div></body></html>"
)


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))


def test_store_html_letter_replaces_word_one():
    install_letters("en")
    assert mts.letter_path("en").suffix == ".docx"
    mts.store_letter_template("en", LETTER.encode(), "html")
    assert {"ref", "subject", "body"} <= mts.letter_report("en").used
    assert mts.letter_path("en").suffix == ".html"
    assert not mts.letter_path("en").with_suffix(".docx").exists()
    assert mts.letter_problems("en") == []


def test_html_letter_without_body_is_a_problem():
    mts.store_letter_template("en", b"<p>{{ ref }}</p>", "html")
    assert any("body" in p for p in mts.letter_problems("en"))


def test_bad_html_uploads_rejected_and_old_letter_kept():
    mts.store_letter_template("en", LETTER.encode(), "html")
    with pytest.raises(ValueError):
        mts.store_letter_template("en", b"{{ body", "html")
    with pytest.raises(ValueError, match="UTF-8"):
        mts.store_letter_template("en", "ع".encode("cp1256"), "html")
    assert mts.letter_problems("en") == []


def test_render_html_escapes_values_and_keeps_line_breaks(tmp_path):
    mts.store_letter_template("en", LETTER.encode(), "html")
    ctx = {
        "ref": "R1",
        "project": {"client": "A & B <i>"},
        "subject": "S",
        "body": "one\ntwo <b>",
    }
    out = documents.render_html(mts.letter_path("en"), ctx, tmp_path / "x.html")
    html = out.read_text(encoding="utf-8")
    assert "A &amp; B &lt;i&gt;" in html
    assert "one<br>two &lt;b&gt;" in html


def test_unknown_placeholder_in_html_is_a_render_error(tmp_path):
    path = tmp_path / "t.html"
    path.write_text("{{ nope }}", encoding="utf-8")
    with pytest.raises(documents.RenderError, match="Unknown placeholder"):
        documents.render_html(path, {}, tmp_path / "o.html")


def test_render_files_uses_html_path_and_reports_missing_engine(tmp_path, monkeypatch):
    mts.store_letter_template("en", LETTER.encode(), "html")
    ctx = {"ref": "R1", "project": {"client": "C"}, "subject": "S", "body": "B"}

    def fake_pdf(html_path, pdf_path):
        pdf_path.write_bytes(b"%PDF-fake")
        return pdf_path

    monkeypatch.setattr(documents, "html_to_pdf", fake_pdf)
    files = documents.render_files(mts.letter_path("en"), ctx, tmp_path, "t")
    assert files.docx_path.suffix == ".html" and files.pdf_path.exists()

    monkeypatch.setattr(documents, "html_pdf_available", lambda: False)
    monkeypatch.undo()
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(documents, "html_pdf_available", lambda: False)
    files = documents.render_files(mts.letter_path("en"), ctx, tmp_path, "u")
    assert files.pdf_path is None and "WeasyPrint" in files.pdf_error
    assert files.docx_path.exists()  # the filled HTML is still available
