import pytest

from secretary.services import smtp
from secretary.services.settings import SmtpSettings, load_smtp, save_smtp


def _settings(port):
    return SmtpSettings(
        host="127.0.0.1",
        port=port,
        security="none",
        sender_name="Dad",
        sender_address="me@test.com",
        bcc_address="archive@test.com",
    )


def test_settings_roundtrip(session):
    assert load_smtp(session) == SmtpSettings()
    new = SmtpSettings(
        host="smtp.x.com", port=587, security="starttls", sender_address="a@x.com"
    )
    save_smtp(session, new)
    assert load_smtp(session) == new


@pytest.mark.parametrize(
    "change, message",
    [
        ({"host": ""}, "host"),
        ({"port": 0}, "Port"),
        ({"security": "weird"}, "Security"),
        ({"sender_address": "nope"}, "sender"),
        ({"bcc_address": "nope"}, "BCC"),
    ],
)
def test_settings_validation(change, message):
    base = {"host": "h", "port": 25, "security": "none", "sender_address": "a@b.com"}
    with pytest.raises(ValueError, match=message):
        SmtpSettings(**{**base, **change}).validate()


def test_login_falls_back_to_sender():
    assert SmtpSettings(sender_address="a@b.com").login == "a@b.com"
    assert SmtpSettings(sender_address="a@b.com", username="u").login == "u"


def test_missing_password_gives_guide(monkeypatch):
    monkeypatch.setattr(smtp, "get_password", lambda login: None)
    with pytest.raises(smtp.MissingPasswordError, match="Settings > Email password"):
        smtp.send_test_email(_settings(25), "x@y.com")


def test_send_with_bcc_and_arabic(monkeypatch, smtp_server):
    handler, port = smtp_server
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    settings = _settings(port)
    msg = smtp.build_message(
        settings,
        to=["client@x.com"],
        subject="إشعار عدم ممانعة",
        body="مرحبا",
        cc=["cc@x.com", "client@x.com"],
        html="<p>مرحبا</p>",
        rtl=True,
    )
    smtp.send_message(settings, msg)

    (envelope,) = handler.envelopes
    assert set(envelope.rcpt_tos) == {
        "client@x.com",
        "cc@x.com",
        "archive@test.com",
    }
    assert len(envelope.rcpt_tos) == 3  # duplicate address sent once
    raw = envelope.content.decode("utf-8", errors="replace")
    assert "archive@test.com" not in raw.split("\r\n\r\n")[0]  # BCC not in headers
    assert 'dir="rtl"' in raw or 'dir=3D"rtl"' in raw


def test_wrong_password_raises(monkeypatch, smtp_server):
    _, port = smtp_server
    monkeypatch.setattr(smtp, "get_password", lambda login: "wrong")
    with pytest.raises(Exception, match="535|authentication"):
        smtp.send_test_email(_settings(port), "x@y.com")


def test_partly_refused_recipients_raise(monkeypatch, smtp_server):
    handler, port = smtp_server
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    settings = _settings(port)
    msg = smtp.build_message(
        settings, to=["client@x.com", "bad@x.com"], subject="s", body="b"
    )
    with pytest.raises(smtp.SmtpSendError, match="bad@x.com") as info:
        smtp.send_message(settings, msg)
    assert info.value.refused == ["bad@x.com"]
    assert handler.envelopes  # the good recipients were still delivered


def test_display_name_with_comma_is_one_recipient(monkeypatch, smtp_server):
    handler, port = smtp_server
    monkeypatch.setattr(smtp, "get_password", lambda login: "pw")
    settings = _settings(port)
    msg = smtp.build_message(
        settings, to=['"Smith, John" <j@x.com>'], subject="s", body="b"
    )
    smtp.send_message(settings, msg)
    assert set(handler.envelopes[0].rcpt_tos) == {"j@x.com", "archive@test.com"}


def test_keyring_failure_is_reported_not_raised_on_page(monkeypatch):
    from keyring.errors import KeyringError

    def boom(*_):
        raise KeyringError("locked")

    monkeypatch.setattr(smtp.keyring, "get_password", boom)
    assert smtp.password_is_set("me@test.com") is False
    with pytest.raises(smtp.MissingPasswordError, match="credential store"):
        smtp.get_password("me@test.com")


def test_damaged_port_setting_falls_back_to_default(session):
    from secretary.db.models import Setting

    session.add(Setting(key="smtp.port", value="abc"))
    session.flush()
    assert load_smtp(session).port == 465


def test_password_from_environment_wins(monkeypatch):
    monkeypatch.setenv("SECRETARY_SMTP_PASSWORD", "from-env")
    assert smtp.get_password("me@test.com") == "from-env"
    assert smtp.password_is_set("me@test.com")
    assert smtp.get_password("") is None


def test_set_password_roundtrip(monkeypatch):
    stored = {}
    monkeypatch.delenv("SECRETARY_SMTP_PASSWORD", raising=False)
    monkeypatch.setattr(
        smtp.keyring,
        "set_password",
        lambda svc, user, pw: stored.update({(svc, user): pw}),
    )
    monkeypatch.setattr(
        smtp.keyring, "get_password", lambda svc, user: stored.get((svc, user))
    )
    smtp.set_password("me@test.com", "s3cret")
    assert smtp.get_password("me@test.com") == "s3cret"
    assert smtp.password_is_set("me@test.com")


def test_set_password_validates_and_reports_keyring_errors(monkeypatch):
    with pytest.raises(ValueError, match="Save the email settings"):
        smtp.set_password("", "x")
    with pytest.raises(ValueError, match="Type the password"):
        smtp.set_password("me@test.com", "")

    def broken(*_):
        raise smtp.KeyringError("locked")

    monkeypatch.setattr(smtp.keyring, "set_password", broken)
    with pytest.raises(ValueError, match="could not be saved"):
        smtp.set_password("me@test.com", "x")
