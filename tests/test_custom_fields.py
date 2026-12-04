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
