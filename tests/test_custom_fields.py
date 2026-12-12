import datetime as dt

import pytest

from secretary.services import custom_fields as cf


def _make(session, label="PO Number", field_type="text", **kw):
    return cf.create_definition(session, "project", label, field_type, **kw)


def test_make_key():
    assert cf.make_key("PO Number") == "po_number"
    assert cf.make_key("  Contract value (AED) ") == "contract_value_aed"
    assert cf.make_key("2nd site") == "f_2nd_site"


def test_create_and_order(session):
    a = _make(session, "Site")
    b = _make(session, "PO Number")
    assert [d.key for d in cf.list_definitions(session, "project")] == [
        "site",
        "po_number",
    ]
    cf.move_definition(session, b, -1)
    assert [d.key for d in cf.list_definitions(session, "project")] == [
        "po_number",
        "site",
    ]
    cf.move_definition(session, b, -1)  # already first: no-op
    assert a.position == 1


def test_duplicate_key_and_bad_input(session):
    _make(session, "Site")
    with pytest.raises(ValueError, match="already exists"):
        _make(session, "SITE")
    with pytest.raises(ValueError, match="Label"):
        _make(session, " ")
    with pytest.raises(ValueError, match="at least one option"):
        _make(session, "Kind", "dropdown")
    with pytest.raises(ValueError, match="Field type"):
        _make(session, "X", "bogus")


def test_number_normalisation(session):
    d = _make(session, "Value", "number")
    assert cf.normalize_value(d, "1,250.50") == "1250.50"
    with pytest.raises(ValueError, match="must be a number"):
        cf.normalize_value(d, "abc")


def test_date_normalisation(session):
    d = _make(session, "Start", "date")
    assert cf.normalize_value(d, dt.date(2026, 12, 4)) == "2026-12-04"
    assert cf.normalize_value(d, "2026-12-04") == "2026-12-04"
    with pytest.raises(ValueError, match="valid date"):
        cf.normalize_value(d, "04/12/2026")


def test_required_and_dropdown(session):
    req = _make(session, "Site", required=True)
    with pytest.raises(ValueError, match="required"):
        cf.normalize_value(req, "  ")
    kind = _make(session, "Kind", "dropdown", options=["A", "B"])
    assert cf.normalize_value(kind, "A") == "A"
    assert cf.normalize_value(kind, "") == ""
    with pytest.raises(ValueError, match="listed options"):
        cf.normalize_value(kind, "C")


def test_arabic_text_roundtrip(session):
    d = _make(session, "Site")
    assert cf.normalize_value(d, " برج خليفة ") == "برج خليفة"


def test_arabic_label_gets_a_generated_key(session):
    a = cf.create_definition(session, "project", "رقم الطلب", "text")
    b = cf.create_definition(session, "project", "الموقع", "text")
    assert (a.key, b.key) == ("field", "field_2")


@pytest.mark.parametrize("key", ["none", "true", "if", "loop"])
def test_template_keywords_rejected_as_message_field_keys(session, key):
    with pytest.raises(ValueError, match="filled in by the program"):
        cf.create_definition(session, "message_type", key.title(), "text", owner_id=1)
    # harmless on projects, where fields are reached as project.<key>
    cf.create_definition(session, "project", key.title(), "text")


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "1e400", "1,5", "1_000", "--1"])
def test_bad_numbers_rejected(session, bad):
    d = cf.create_definition(session, "project", "Amount", "number")
    with pytest.raises(ValueError, match="must be a number"):
        cf.normalize_value(d, bad)


def test_number_formats_accepted(session):
    d = cf.create_definition(session, "project", "Amount", "number")
    assert cf.normalize_value(d, "1,250.50") == "1250.50"
    assert cf.normalize_value(d, 12) == "12"
    assert cf.normalize_value(d, ".5") == "0.5"


def test_datetime_stored_as_date(session):
    d = cf.create_definition(session, "project", "When", "date")
    assert cf.normalize_value(d, dt.datetime(2026, 1, 2, 15, 30)) == "2026-01-02"


def test_defaults_are_validated(session):
    with pytest.raises(ValueError, match="must be a number"):
        cf.create_definition(session, "project", "N", "number", default="abc")
    with pytest.raises(ValueError, match="listed options"):
        cf.create_definition(
            session, "project", "D", "dropdown", options=["a"], default="b"
        )
    ok = cf.create_definition(session, "project", "M", "number", default="5")
    assert ok.default == "5"
    # a required field may still have no default
    assert cf.create_definition(session, "project", "R", "text", required=True)


def test_positions_stay_unique_after_a_delete(session):
    a = cf.create_definition(session, "project", "A", "text")
    cf.create_definition(session, "project", "B", "text")
    cf.delete_definition(session, a)
    c = cf.create_definition(session, "project", "C", "text")
    positions = [d.position for d in cf.list_definitions(session, "project")]
    assert len(set(positions)) == len(positions) and c.position == max(positions)


def test_deleting_a_project_field_removes_its_values(session):
    from secretary.services import directory

    d = cf.create_definition(session, "project", "PO", "text")
    client = directory.create_client(session, "Acme")
    p = directory.create_project(session, client, "Site", custom_values={"po": "7"})
    cf.delete_definition(session, d)
    assert p.custom_values == {}
    cf.create_definition(session, "project", "PO", "number")  # same key, new type
    assert directory.create_project(session, client, "S2").custom_values == {"po": ""}


def test_project_field_cannot_be_named_like_a_dict_method(session):
    with pytest.raises(ValueError, match="filled in by the program"):
        cf.create_definition(session, "project", "Items", "text")
    with pytest.raises(ValueError, match="filled in by the program"):
        cf.create_definition(session, "project", "Values", "text")
