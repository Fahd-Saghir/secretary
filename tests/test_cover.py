import pytest

from secretary.services import cover


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))


def test_defaults_exist_for_both_languages():
    assert "{{ ref }}" in cover.get_cover_note("en")
    assert "{{ ref }}" in cover.get_cover_note("ar")


def test_save_render_and_restore_default():
    cover.save_cover_note("en", "Hi {{ recipient.name }}, see {{ ref }}.")
    ctx = {"recipient": {"name": "Sam"}, "ref": "R1"}
    assert cover.render_cover_note("en", ctx) == "Hi Sam, see R1."
    cover.save_cover_note("en", "")
    assert cover.get_cover_note("en") == cover.DEFAULTS["en"]


def test_default_greeting_uses_the_recipient_name():
    context = {"recipient": {"name": "SEWA"}, "ref": "R1", "project": {"name": "Tower"}}
    assert cover.render_cover_note("en", context).startswith("Dear SEWA,")
    assert "السادة / SEWA المحترمين" in cover.render_cover_note("ar", context)


def test_notes_can_use_the_old_authority_name_but_not_contacts():
    cover.save_cover_note("en", "To {{ authority.name }}")
    ctx = {"authority": {"name": "SEWA"}}
    assert cover.render_cover_note("en", ctx) == "To SEWA"
    with pytest.raises(ValueError, match="Unknown placeholders: contact"):
        cover.save_cover_note("en", "Dear {{ contact.name }}")


def test_unknown_placeholder_rejected():
    with pytest.raises(ValueError, match="Unknown placeholders"):
        cover.save_cover_note("en", "Hi {{ nope }}")


def test_misspelt_part_of_a_placeholder_is_rejected_on_save(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="nam"):
        cover.save_cover_note("en", "Dear {{ recipient.nam }}")
    cover.save_cover_note("en", "Dear {{ recipient.name }}, re {{ project.anything }}")
