import pytest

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
