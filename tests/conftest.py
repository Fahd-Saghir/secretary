import socket
from pathlib import Path

import pytest
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult

from secretary.db import init_db, make_engine, session_scope


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(tmp_path / "test.db")
    init_db(engine)
    yield engine
    engine.dispose()  # Windows keeps the file locked otherwise


@pytest.fixture
def session(engine):
    with session_scope(engine) as session:
        yield session


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Capture:
    def __init__(self):
        self.envelopes = []

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        if address.startswith("bad@"):
            return "550 no such user"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        self.envelopes.append(envelope)
        return "250 OK"


@pytest.fixture
def smtp_server():
    """A fake SMTP server; login is me@test.com / pw. Yields (handler, port)."""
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


SAMPLES = Path(__file__).parent.parent / "examples" / "templates"


def install_letters(*languages: str) -> None:
    """Upload the fake sample letter templates (needs SECRETARY_DATA_DIR set)."""
    from secretary.services import message_types as mts

    for language in languages or ("en", "ar"):
        mts.store_letter_template(
            language, (SAMPLES / f"letter_{language}.docx").read_bytes()
        )
