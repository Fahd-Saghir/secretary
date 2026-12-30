import io

import pytest
from conftest import SAMPLES, install_letters
from docx import Document

from secretary.services import directory, documents, variables
from secretary.services import message_types as mts


@pytest.fixture(autouse=True)
def data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path / "data"))


def _letter_bytes(*lines: str) -> bytes:
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _noc(session, languages=("en", "ar")):
    mt = mts.create_message_type(session, "NOC", *languages)
    for t in mt.templates:
        mts.update_template_texts(
            session, t, "NOC - {{ project.name }}", "Dear {{ recipient.name }}"
        )
    return mt


# ---- creating and editing message types --------------------------------------


def test_create_with_two_languages(session):
    mt = mts.create_message_type(session, "NOC", "ar", "en")
    assert [(t.language, t.is_primary) for t in mt.templates] == [
        ("ar", True),
        ("en", False),
    ]
    assert mt.tracked_as_invoice is False


def test_create_as_invoice(session):
    mt = mts.create_message_type(session, "Invoice", "en", tracked_as_invoice=True)
    assert mt.tracked_as_invoice is True
    assert [t.language for t in mt.templates] == ["en"]


def test_create_validation(session):
    mts.create_message_type(session, "NOC", "en")
    with pytest.raises(ValueError, match="already exists"):
        mts.create_message_type(session, "noc", "en")
    with pytest.raises(ValueError, match="differ"):
        mts.create_message_type(session, "X", "en", "en")
    with pytest.raises(ValueError, match="primary language"):
        mts.create_message_type(session, "Y", "")
    with pytest.raises(ValueError, match="primary language"):
        mts.create_message_type(session, "Y", "fr")
    with pytest.raises(ValueError, match="Unknown second"):
        mts.create_message_type(session, "Z", "en", "fr")
    with pytest.raises(ValueError, match="Name"):
        mts.create_message_type(session, " ", "en")
    with pytest.raises(ValueError, match="at most"):
        mts.create_message_type(session, "x" * 201, "en")


def test_second_language_limits(session):
    mt = mts.create_message_type(session, "NOC", "en")
    mts.add_secondary_language(session, mt, "ar")
    with pytest.raises(ValueError, match="at most two"):
        mts.add_secondary_language(session, mt, "en")
    assert [t.language for t in mt.templates] == ["en", "ar"]


def test_second_language_must_be_new_and_known(session):
    mt = mts.create_message_type(session, "NOC", "en")
    with pytest.raises(ValueError, match="does not have yet"):
        mts.add_secondary_language(session, mt, "en")
    with pytest.raises(ValueError, match="does not have yet"):
        mts.add_secondary_language(session, mt, "fr")


def test_default_cc_validated_and_normalised(session):
    mt = _noc(session)
    mts.update_message_type(session, mt, "NOC", "a@x.com; b@y.com", False)
    assert mt.default_cc == "a@x.com, b@y.com"
    assert mts.default_cc_list(mt) == ["a@x.com", "b@y.com"]
    with pytest.raises(ValueError, match="not a valid email"):
        mts.update_message_type(session, mt, "NOC", "nope", False)


def test_update_can_toggle_invoice_tracking(session):
    mt = _noc(session)
    mts.update_message_type(session, mt, "NOC", "", True)
    assert mt.tracked_as_invoice is True
    mts.update_message_type(session, mt, "NOC", "", False)
    assert mt.tracked_as_invoice is False


def test_failed_update_does_not_change_the_type(session):
    mt = _noc(session)
    with pytest.raises(ValueError, match="not a valid email"):
        mts.update_message_type(session, mt, "Renamed", "nope", True)
    assert (mt.name, mt.tracked_as_invoice) == ("NOC", False)


def test_rename_to_an_existing_name_is_refused(session):
    mts.create_message_type(session, "Invoice", "en")
    mt = _noc(session)
    with pytest.raises(ValueError, match="already exists"):
        mts.update_message_type(session, mt, "invoice", "", False)
    mts.update_message_type(session, mt, "NOC", "", False)  # own name is fine


def test_message_type_names_ignore_unicode_case(session):
    mts.create_message_type(session, "École", "en")
    with pytest.raises(ValueError, match="already exists"):
        mts.create_message_type(session, "école", "en")


def test_archiving_hides_from_the_default_list(session):
    mt = _noc(session)
    mts.set_archived(session, mt, True)
    assert mts.list_message_types(session) == []
    assert mts.list_message_types(session, include_archived=True) == [mt]


def test_bad_placeholder_syntax_rejected(session):
    mt = mts.create_message_type(session, "NOC", "en")
    with pytest.raises(ValueError, match="syntax"):
        mts.update_template_texts(session, mt.templates[0], "Hi {{ oops", "Body")
    with pytest.raises(ValueError, match="syntax"):
        mts.update_template_texts(session, mt.templates[0], "Hi", "Body {{ oops")


# ---- the shared letter templates ---------------------------------------------


def test_letter_path_is_per_language(session):
    assert mts.letter_path("en").name == "letter_en.docx"
    assert mts.letter_path("ar").parent == mts.templates_root()


def test_store_letter_template_valid(session):
    mts.store_letter_template("en", (SAMPLES / "letter_en.docx").read_bytes())
    used = mts.letter_report("en").used
    assert {"ref", "recipient", "project", "subject", "body"} <= used
    assert mts.letter_path("en").exists()
    assert mts.letter_problems("en") == []


def test_store_letter_template_reports_unknown_placeholders(session):
    mts.store_letter_template(
        "en", _letter_bytes("{{ body }}", "{{ work_description }}")
    )
    assert "work_description" in mts.letter_report("en").used
    assert mts.letter_path("en").exists()  # still saved; the caller warns
    problems = " ".join(mts.letter_problems("en"))
    assert "unknown placeholders" in problems and "work_description" in problems


def test_store_letter_template_unknown_language(session):
    with pytest.raises(ValueError, match="Unknown language"):
        mts.store_letter_template("fr", b"x")


def test_rejects_non_docx_upload(session):
    with pytest.raises(ValueError, match="not a valid Word"):
        mts.store_letter_template("en", b"definitely not a docx")
    assert not mts.letter_path("en").exists()


def test_oversized_upload_rejected(session):
    with pytest.raises(ValueError, match="too large"):
        mts.store_letter_template("en", b"x" * (mts.MAX_TEMPLATE_BYTES + 1))
    assert not mts.letter_path("en").exists()


def test_failed_reupload_keeps_the_working_template(session):
    good = (SAMPLES / "letter_en.docx").read_bytes()
    mts.store_letter_template("en", good)

    with pytest.raises(documents.RenderError, match="syntax"):
        mts.store_letter_template("en", _letter_bytes("{{ oops"))
    with pytest.raises(ValueError, match="not a valid Word"):
        mts.store_letter_template("en", b"nope")

    assert mts.letter_path("en").read_bytes() == good
    assert not list(mts.letter_path("en").parent.glob("*.new"))


def test_locked_template_file_gives_friendly_error(session, monkeypatch):
    good = (SAMPLES / "letter_en.docx").read_bytes()

    def locked(*_):
        raise PermissionError("in use")

    monkeypatch.setattr(mts.os, "replace", locked)
    with pytest.raises(ValueError, match="in use"):
        mts.store_letter_template("en", good)
    assert not list(mts.templates_root().glob("*.new"))


def test_letter_problems_missing_and_corrupt(session):
    assert "no letter template uploaded" in mts.letter_problems("ar")[0]
    assert mts.letter_problems("ar")[0].startswith("Arabic")
    install_letters("en")
    mts.letter_path("en").write_bytes(b"truncated")  # e.g. quarantined by antivirus
    assert "could not be read" in " ".join(mts.letter_problems("en"))


# ---- checks -------------------------------------------------------------------


def test_check_message_type_lists_every_gap(session):
    mt = mts.create_message_type(session, "NOC", "en", "ar")
    install_letters("en")
    problems = mts.check_message_type(mt)
    assert any("Arabic: no letter template" in p for p in problems)
    assert any("English: the subject is empty" in p for p in problems)
    assert any("English: the text is empty" in p for p in problems)

    install_letters("ar")
    for t in mt.templates:
        mts.update_template_texts(
            session, t, "NOC - {{ project.name }}", "Dear {{ recipient.name }}"
        )
    assert mts.check_message_type(mt) == []
    assert mts.ready_languages(mt) == ["en", "ar"]


def test_ready_languages_needs_only_one_working_language(session):
    mt = _noc(session)
    install_letters("en")  # no Arabic letter
    assert mts.ready_languages(mt) == ["en"]


def test_check_reports_unknown_placeholders_in_subject_and_text(session):
    mt = mts.create_message_type(session, "NOC", "en")
    install_letters("en")
    mts.update_template_texts(session, mt.templates[0], "Hi {{ nonsense }}", "{{ x }}")
    problems = mts.check_message_type(mt)
    assert any("subject uses unknown placeholders: nonsense" in p for p in problems)
    assert any("text uses unknown placeholders: x" in p for p in problems)


def test_amount_and_due_date_only_allowed_on_invoice_types(session):
    install_letters("en")
    plain = mts.create_message_type(session, "Plain", "en")
    invoice = mts.create_message_type(session, "Invoice", "en", tracked_as_invoice=True)
    for mt in (plain, invoice):
        mts.update_template_texts(
            session,
            mt.templates[0],
            "Invoice {{ ref }}",
            "Please pay {{ amount }} by {{ due_date }}.",
        )
    assert mts.check_message_type(invoice) == []
    problems = " ".join(mts.check_message_type(plain))
    assert "amount, due_date" in problems
    # switching the type to an invoice makes the same text valid
    mts.update_message_type(session, plain, "Plain", "", True)
    assert mts.check_message_type(plain) == []
    assert mts.allowed_placeholders(plain) >= variables.INVOICE_NAMES


def test_project_fields_are_not_bare_placeholders(session):
    mt = mts.create_message_type(session, "NOC", "en")
    install_letters("en")
    mts.update_template_texts(session, mt.templates[0], "{{ project.site }}", "x")
    assert mts.check_message_type(mt) == []  # project.<field> is fine


def test_bad_syntax_already_stored_is_a_reported_problem(session):
    mt = _noc(session, ("en",))
    install_letters("en")
    mt.templates[0].subject_template = "Hi {{ oops"  # e.g. stored by an old version
    assert any("subject:" in p and "syntax" in p for p in mts.check_message_type(mt))


# ---- test render --------------------------------------------------------------


def test_render_sample_english(session, tmp_path):
    mt = _noc(session, ("en",))
    install_letters("en")
    result = mts.render_sample(session, mt, mt.templates[0], tmp_path / "out")
    assert result.subject == "NOC - Sample Project"
    assert result.body == "Dear Sample Recipient"
    assert result.files.docx_path.exists()
    text = "\n".join(p.text for p in Document(str(result.files.docx_path)).paragraphs)
    assert "Sample Recipient\nPO Box 1\nSample City" in text  # the recipient block
    # PDF needs Word; either way the Word output must be available
    assert result.files.pdf_path is not None or result.files.pdf_error


def test_recipient_fields_and_the_authority_alias_are_usable_in_texts(
    session, tmp_path
):
    mt = mts.create_message_type(session, "NOC", "en")
    install_letters("en")
    template = mt.templates[0]
    mts.update_template_texts(
        session,
        template,
        "{{ authority.name }}",
        "{{ recipient.address }} {{ authority.address }} {{ recipient.name }}"
        "\n{{ recipient }}",
    )
    assert mts.check_template(mt, template) == []
    result = mts.render_sample(session, mt, template, tmp_path / "out")
    assert result.subject == "Sample Recipient"
    assert result.body == (
        "PO Box 1\nSample City PO Box 1\nSample City Sample Recipient"
        "\nSample Recipient\nPO Box 1\nSample City"
    )


@pytest.mark.parametrize("text", ["{{ contact.name }}", "{{ contacts }}"])
def test_contact_fields_are_not_ready_to_send(session, text):
    mt = mts.create_message_type(session, "NOC", "en")
    install_letters("en")
    mts.update_template_texts(session, mt.templates[0], "NOC", text)
    assert mts.check_template(mt, mt.templates[0])


@pytest.mark.parametrize("key", ["authority", "recipient"])
def test_a_custom_field_cannot_take_an_authority_name(session, key):
    from secretary.services import custom_fields

    with pytest.raises(ValueError, match="filled in by the program"):
        custom_fields.create_definition(
            session, "message_type", "Name", "text", key=key
        )


def test_every_listed_placeholder_is_a_known_name():
    from secretary.services import custom_fields

    names = {v.name.split(".")[0] for v in variables.VARIABLES}
    assert names - variables.INVOICE_NAMES <= custom_fields.RESERVED_KEYS
    listed = {v.name for v in variables.VARIABLES}
    assert {"recipient.name", "recipient.address", "recipient"} <= listed
    assert not any(n.startswith(("authority", "contact")) for n in listed)
    assert "authority" in custom_fields.RESERVED_KEYS  # the old name stays reserved


def test_render_sample_of_an_invoice_fills_amount_and_due_date(session, tmp_path):
    mt = mts.create_message_type(session, "Invoice", "en", tracked_as_invoice=True)
    install_letters("en")
    mts.update_template_texts(
        session, mt.templates[0], "Invoice", "Pay {{ amount }} by {{ due_date }}"
    )
    result = mts.render_sample(session, mt, mt.templates[0], tmp_path / "out")
    assert result.body.startswith("Pay 1000 by 20")


def test_render_sample_needs_letter_and_valid_text(session, tmp_path):
    mt = _noc(session, ("en",))
    en = mt.templates[0]
    with pytest.raises(documents.RenderError, match="Upload a letter template"):
        mts.render_sample(session, mt, en, tmp_path)
    install_letters("en")
    en.subject_template = "Hi {{ ghost }}"
    with pytest.raises(documents.RenderError, match="ghost"):
        mts.render_sample(session, mt, en, tmp_path)


def test_sample_subject_is_one_line(session, tmp_path):
    mt = _noc(session, ("en",))
    install_letters("en")
    mts.update_template_texts(session, mt.templates[0], "NOC\n{{ ref }}", "Body")
    result = mts.render_sample(session, mt, mt.templates[0], tmp_path / "out")
    assert "\n" not in result.subject


def test_directory_unchanged_by_message_types(session):
    # sanity: unrelated services still work in the same session
    assert directory.create_project(session, "Acme").name == "Acme"
