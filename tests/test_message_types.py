import io
from pathlib import Path

import pytest
from docx import Document

from secretary.services import custom_fields, directory, documents
from secretary.services import message_types as mts

SAMPLES = Path(__file__).parent.parent / "examples" / "templates"


@pytest.fixture(autouse=True)
def data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))


def _noc(session):
    mt = mts.create_message_type(session, "NOC", "noc", "editable", "en", "ar")
    mts.add_field(session, mt, "Work Description", "long_text", required=True)
    mts.add_field(session, mt, "Valid Until", "date")
    return mt


def test_create_with_two_languages(session):
    mt = mts.create_message_type(session, "NOC", "noc", "editable", "ar", "en")
    assert [(t.language, t.is_primary) for t in mt.templates] == [
        ("ar", True),
        ("en", False),
    ]


def test_create_validation(session):
    mts.create_message_type(session, "NOC", "noc", "editable", "en")
    with pytest.raises(ValueError, match="already exists"):
        mts.create_message_type(session, "noc", "noc", "editable", "en")
    with pytest.raises(ValueError, match="differ"):
        mts.create_message_type(session, "X", "noc", "editable", "en", "en")
    with pytest.raises(ValueError, match="primary language"):
        mts.create_message_type(session, "Y", "noc", "editable", "")
    with pytest.raises(ValueError, match="Name"):
        mts.create_message_type(session, " ", "noc", "editable", "en")


def test_second_language_limits(session):
    mt = mts.create_message_type(session, "NOC", "noc", "fixed", "en")
    mts.add_secondary_language(session, mt, "ar")
    with pytest.raises(ValueError, match="at most two"):
        mts.add_secondary_language(session, mt, "en")
    assert [t.language for t in mt.templates] == ["en", "ar"]


def test_default_cc_validated_and_normalised(session):
    mt = _noc(session)
    mts.update_message_type(session, mt, "NOC", "noc", "fixed", "a@x.com; b@y.com")
    assert mt.default_cc == "a@x.com, b@y.com"
    with pytest.raises(ValueError, match="not a valid email"):
        mts.update_message_type(session, mt, "NOC", "noc", "fixed", "nope")


def test_fields_are_per_message_type_and_reserved_keys_blocked(session):
    a = mts.create_message_type(session, "A", "other", "free", "en")
    b = mts.create_message_type(session, "B", "other", "free", "en")
    mts.add_field(session, a, "Amount", "number")
    mts.add_field(session, b, "Amount", "number")  # same key, other type: fine
    with pytest.raises(ValueError, match="already exists"):
        mts.add_field(session, a, "amount", "number")
    with pytest.raises(ValueError, match="filled in by the program"):
        mts.add_field(session, a, "Date", "date")
    assert [f.key for f in mts.list_fields(session, a)] == ["amount"]


def test_project_fields_unaffected_by_message_type_fields(session):
    mt = mts.create_message_type(session, "A", "other", "free", "en")
    mts.add_field(session, mt, "Site", "text")
    custom_fields.create_definition(session, "project", "Site", "text")  # no clash
    with pytest.raises(ValueError, match="filled in by the program"):
        custom_fields.create_definition(session, "project", "Name", "text")


def test_invoice_tracking_rules(session):
    mt = mts.create_message_type(session, "Invoice", "invoice", "editable", "en")
    mts.add_field(session, mt, "Amount", "number")
    mts.add_field(session, mt, "Due", "date")
    mts.add_field(session, mt, "Note", "text")
    with pytest.raises(ValueError, match="Number field"):
        mts.set_invoice_tracking(session, mt, True, "note")
    with pytest.raises(ValueError, match="Date field"):
        mts.set_invoice_tracking(session, mt, True, "amount", "note")
    mts.set_invoice_tracking(session, mt, True, "amount", "due")
    assert (mt.tracked_as_invoice, mt.amount_field_key) == (True, "amount")
    amount = next(f for f in mts.list_fields(session, mt) if f.key == "amount")
    with pytest.raises(ValueError, match="invoice tracking"):
        mts.delete_field(session, mt, amount)
    mts.set_invoice_tracking(session, mt, False)
    mts.delete_field(session, mt, amount)


def test_store_template_and_check(session):
    mt = _noc(session)
    en, ar = mt.templates
    en_vars = mts.store_template_file(
        session, en, (SAMPLES / "sample_noc_en.docx").read_bytes()
    )
    assert {"ref", "contact", "work_description", "valid_until"} <= en_vars
    assert mts.template_path(en).exists()

    # still missing: Arabic file and all email text
    problems = mts.check_message_type(session, mt)
    assert any("Arabic: no Word template" in p for p in problems)
    assert any("English: the email subject is empty" in p for p in problems)

    mts.store_template_file(session, ar, (SAMPLES / "sample_noc_ar.docx").read_bytes())
    for t in mt.templates:
        mts.update_template_texts(
            session, t, "NOC - {{ project.name }}", "Dear {{ contact.name }}"
        )
    assert mts.check_message_type(session, mt) == []


def test_check_reports_unknown_placeholders(session):
    mt = mts.create_message_type(session, "NOC", "noc", "editable", "en")
    en = mt.templates[0]
    mts.store_template_file(session, en, (SAMPLES / "sample_noc_en.docx").read_bytes())
    mts.update_template_texts(session, en, "Hi {{ nonsense }}", "Body")
    problems = " ".join(mts.check_message_type(session, mt))
    assert "work_description" in problems  # docx field not defined on this type
    assert "nonsense" in problems


def test_rejects_non_docx_upload(session):
    mt = mts.create_message_type(session, "NOC", "noc", "editable", "en")
    with pytest.raises(ValueError, match="not a valid Word"):
        mts.store_template_file(session, mt.templates[0], b"definitely not a docx")
    assert mt.templates[0].template_file == ""


def test_bad_placeholder_syntax_rejected(session):
    mt = mts.create_message_type(session, "NOC", "noc", "editable", "en")
    with pytest.raises(ValueError, match="syntax"):
        mts.update_template_texts(session, mt.templates[0], "Hi {{ oops", "Body")


def test_render_sample_english(session, tmp_path):
    mt = _noc(session)
    en = mt.templates[0]
    mts.store_template_file(session, en, (SAMPLES / "sample_noc_en.docx").read_bytes())
    mts.update_template_texts(
        session, en, "NOC - {{ project.name }}", "Dear {{ contact.name }}"
    )
    result = mts.render_sample(session, mt, en, tmp_path / "out")
    assert result.subject == "NOC - Sample Project"
    assert result.body == "Dear Sam Carter"
    assert result.files.docx_path.exists()
    # PDF needs Word; either way the Word output must be available
    assert result.files.pdf_path is not None or result.files.pdf_error


def test_render_sample_needs_template_and_valid_text(session, tmp_path):
    mt = _noc(session)
    en = mt.templates[0]
    with pytest.raises(documents.RenderError, match="Upload a Word template"):
        mts.render_sample(session, mt, en, tmp_path)
    mts.store_template_file(session, en, (SAMPLES / "sample_noc_en.docx").read_bytes())
    mts.update_template_texts(session, en, "Hi {{ ghost }}", "x")
    with pytest.raises(documents.RenderError, match="ghost"):
        mts.render_sample(session, mt, en, tmp_path)


def test_directory_unchanged_by_message_types(session):
    # sanity: unrelated services still work in the same session
    assert directory.create_client(session, "Acme").name == "Acme"


def test_failed_reupload_keeps_the_working_template(session):
    mt = _noc(session)
    en = mt.templates[0]
    good = (SAMPLES / "sample_noc_en.docx").read_bytes()
    mts.store_template_file(session, en, good)

    broken = Document(io.BytesIO(good))
    broken.paragraphs[0].text = "{{ oops"  # valid .docx, broken placeholder
    buffer = io.BytesIO()
    broken.save(buffer)
    with pytest.raises(documents.RenderError, match="syntax"):
        mts.store_template_file(session, en, buffer.getvalue())

    assert mts.template_path(en).read_bytes() == good
    assert not list(mts.template_path(en).parent.glob("*.new"))


def test_oversized_upload_rejected(session):
    mt = _noc(session)
    with pytest.raises(ValueError, match="too large"):
        mts.store_template_file(
            session, mt.templates[0], b"x" * (mts.MAX_TEMPLATE_BYTES + 1)
        )


def test_message_type_names_ignore_unicode_case(session):
    mts.create_message_type(session, "École", "noc", "editable", "en")
    with pytest.raises(ValueError, match="already exists"):
        mts.create_message_type(session, "école", "noc", "editable", "en")


def test_failed_update_does_not_change_the_type(session):
    mt = _noc(session)
    with pytest.raises(ValueError, match="not a valid email"):
        mts.update_message_type(session, mt, "Renamed", "noc", "fixed", "nope")
    assert mt.name == "NOC"


def test_corrupt_template_file_is_a_reported_problem_not_a_crash(session):
    mt = _noc(session)
    en = mt.templates[0]
    mts.store_template_file(session, en, (SAMPLES / "sample_noc_en.docx").read_bytes())
    mts.template_path(en).write_bytes(b"truncated")  # e.g. quarantined by antivirus
    problems = " ".join(mts.check_message_type(session, mt))
    assert "could not be read" in problems


def test_sample_subject_is_one_line(session, tmp_path):
    mt = _noc(session)
    en = mt.templates[0]
    mts.store_template_file(session, en, (SAMPLES / "sample_noc_en.docx").read_bytes())
    mts.update_template_texts(session, en, "NOC {{ work_description }}", "Body")
    result = mts.render_sample(session, mt, en, tmp_path / "out")
    assert "\n" not in result.subject


def test_locked_template_file_gives_friendly_error(session, monkeypatch):
    mt = _noc(session)
    good = (SAMPLES / "sample_noc_en.docx").read_bytes()

    def locked(*_):
        raise PermissionError("in use")

    monkeypatch.setattr(mts.os, "replace", locked)
    with pytest.raises(ValueError, match="in use"):
        mts.store_template_file(session, mt.templates[0], good)
