"""Generate FAKE sample Word templates (English and Arabic) for tests and demos.

Run:  uv run python examples/make_sample_templates.py

Real company templates must never be committed; only these fake ones.
"""

from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

OUT = Path(__file__).parent / "templates"

EN = {
    "letterhead": "SAMPLE SUBCONTRACTOR LLC (fake letterhead)",
    "lines": [
        "Ref: {{ ref }}",
        "Date: {{ date_long }}",
        "To: {{ contact.name }}, {{ contact.role }}",
        "{{ client.name }}",
        "Subject: {{ subject }}",
        "Project: {{ project.name }} ({{ project.code }})",
        "{{ body }}",
        "Work covered: {{ work_description }}",
        "Valid until: {{ valid_until }}",
        "Yours faithfully,",
        "Sample Subcontractor LLC",
        "[ company stamp goes here ]",
    ],
}
AR = {
    "letterhead": "شركة المقاول من الباطن (ترويسة تجريبية)",
    "lines": [
        "المرجع: {{ ref }}",
        "التاريخ: {{ date_long }}",
        "إلى: {{ contact.name }}، {{ contact.role }}",
        "{{ client.name }}",
        "الموضوع: {{ subject }}",
        "المشروع: {{ project.name }} ({{ project.code }})",
        "{{ body }}",
        "نطاق العمل: {{ work_description }}",
        "صالح حتى: {{ valid_until }}",
        "وتفضلوا بقبول فائق الاحترام،",
        "شركة المقاول من الباطن",
        "[ مكان ختم الشركة ]",
    ],
}


def _rtl_paragraph(paragraph) -> None:
    # No explicit alignment: in a bidi paragraph the default is the right edge.
    paragraph._p.get_or_add_pPr().append(OxmlElement("w:bidi"))


def _add_text(paragraph, text: str, rtl: bool, bold: bool = False, size: int = 12):
    run = paragraph.add_run(text)  # one run per line keeps placeholders intact
    run.bold = bold
    run.font.size = Pt(size)
    run.font.name = "Arial"
    if rtl:
        rpr = run._r.get_or_add_rPr()
        rpr.append(OxmlElement("w:rtl"))
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is not None:
            fonts.set(qn("w:cs"), "Arial")
        size_cs = OxmlElement("w:szCs")
        size_cs.set(qn("w:val"), str(size * 2))
        rpr.append(size_cs)


def make(path: Path, content: dict, rtl: bool) -> None:
    doc = Document()
    header = doc.sections[0].header.paragraphs[0]
    _add_text(header, content["letterhead"], rtl, bold=True, size=14)
    if rtl:
        _rtl_paragraph(header)
    for line in content["lines"]:
        paragraph = doc.add_paragraph()
        _add_text(paragraph, line, rtl)
        if rtl:
            _rtl_paragraph(paragraph)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


def make_samples(out: Path = OUT) -> tuple[Path, Path]:
    en, ar = out / "sample_noc_en.docx", out / "sample_noc_ar.docx"
    make(en, EN, rtl=False)
    make(ar, AR, rtl=True)
    return en, ar


if __name__ == "__main__":
    for p in make_samples():
        print("wrote", p)
