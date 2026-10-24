import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def database_url(tmp_path):
    # Every test gets its own database file.
    return "sqlite:///" + (tmp_path / "test.db").as_posix()


@pytest.fixture
def make_app(database_url):
    # Each call creates a new application instance on the same database file.
    return lambda: create_app(database_url)


@pytest.fixture
def client(make_app):
    with TestClient(make_app()) as test_client:
        yield test_client
