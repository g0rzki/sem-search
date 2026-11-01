import pytest
from fastapi.testclient import TestClient

from app.main import create_app


class FakeEurekaClient:
    """Eureka client test double: no network, records the lifecycle."""

    def __init__(self):
        self.started = False
        self.stopped = False

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True


@pytest.fixture
def database_url(tmp_path):
    # Every test gets its own database file.
    return "sqlite:///" + (tmp_path / "test.db").as_posix()


@pytest.fixture
def registry():
    return FakeEurekaClient()


@pytest.fixture
def client(database_url, registry):
    with TestClient(create_app(database_url, registry)) as test_client:
        yield test_client
