import pytest

from secretary.services import cover


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))


def test_defaults_exist_for_both_languages():
    assert "{{ ref }}" in cover.get_cover_note("en")
    assert "{{ ref }}" in cover.get_cover_note("ar")


def test_save_render_and_restore_default():
    cover.save_cover_note("en", "Hi {{ contact.name }}, see {{ ref }}.")
    ctx = {"contact": {"name": "Sam"}, "ref": "R1"}
    assert cover.render_cover_note("en", ctx) == "Hi Sam, see R1."
    cover.save_cover_note("en", "")
    assert cover.get_cover_note("en") == cover.DEFAULTS["en"]


def test_default_greeting_falls_back_to_the_title():
    context = {"contact": {"name": "", "title": "Plan Drawer"}, "ref": "R1"}
    context["project"] = {"name": "Tower"}
    assert cover.render_cover_note("en", context).startswith("Dear Plan Drawer,")
    context["contact"]["name"] = "Sam"
    assert cover.render_cover_note("en", context).startswith("Dear Sam,")
    assert "Plan Drawer" in cover.render_cover_note(
        "ar", {**context, "contact": {"name": "", "title": "Plan Drawer"}}
    )


def test_notes_can_use_the_authority_and_contact_title():
    cover.save_cover_note("en", "To {{ contact.title }} at {{ authority.name }}")
    ctx = {"contact": {"title": "Chief"}, "authority": {"name": "SEWA"}}
    assert cover.render_cover_note("en", ctx) == "To Chief at SEWA"


def test_unknown_placeholder_rejected():
    with pytest.raises(ValueError, match="Unknown placeholders"):
        cover.save_cover_note("en", "Hi {{ nope }}")


def test_misspelt_part_of_a_placeholder_is_rejected_on_save(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETARY_DATA_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="nam"):
        cover.save_cover_note("en", "Dear {{ contact.nam }}")
    cover.save_cover_note("en", "Dear {{ contact.name }}, re {{ project.anything }}")
