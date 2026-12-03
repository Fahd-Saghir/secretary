import socket

import pytest
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult

from secretary.services import smtp
from secretary.services.settings import SmtpSettings, load_smtp, save_smtp


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Capture:
    def __init__(self):
        self.envelopes = []

    async def handle_DATA(self, server, session, envelope):
        self.envelopes.append(envelope)
        return "250 OK"


@pytest.fixture
def smtp_server():
    handler = _Capture()
    port = _free_port()

    def authenticator(server, session, envelope, mechanism, auth_data):
        ok = auth_data.login == b"me@test.com" and auth_data.password == b"pw"
        # handled=False lets the server send the standard 235/535 reply
        return AuthResult(success=ok, handled=False)

    controller = Controller(
        handler,
        hostname="127.0.0.1",
        port=port,
        authenticator=authenticator,
        auth_require_tls=False,
    )
    controller.start()
    yield handler, port
    controller.stop()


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
    with pytest.raises(smtp.MissingPasswordError, match="keyring set secretary-smtp"):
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
        cc=["cc@x.com"],
        html="<p>مرحبا</p>",
        rtl=True,
    )
    smtp.send_message(settings, msg, bcc=["extra@x.com"])

    (envelope,) = handler.envelopes
    assert set(envelope.rcpt_tos) == {
        "client@x.com",
        "cc@x.com",
        "extra@x.com",
        "archive@test.com",
    }
    raw = envelope.content.decode("utf-8", errors="replace")
    assert "archive@test.com" not in raw.split("\r\n\r\n")[0]  # BCC not in headers
    assert 'dir="rtl"' in raw or 'dir=3D"rtl"' in raw


def test_wrong_password_raises(monkeypatch, smtp_server):
    _, port = smtp_server
    monkeypatch.setattr(smtp, "get_password", lambda login: "wrong")
    with pytest.raises(Exception, match="535|authentication"):
        smtp.send_test_email(_settings(port), "x@y.com")
