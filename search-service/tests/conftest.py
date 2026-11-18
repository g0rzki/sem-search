import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.messaging import InMemoryEventBroker


class FakeEurekaClient:
    """Eureka client test double: no network, records the lifecycle and the calls."""

    def __init__(self):
        self.started = False
        self.stopped = False
        self.response = None
        self.error = None
        self.calls = []

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

    async def do_service(self, service_name, path, return_type=None, timeout=None):
        self.calls.append((service_name, path, return_type, timeout))
        if self.error is not None:
            raise self.error
        return self.response


@pytest.fixture
def database_url(tmp_path):
    # Every test gets its own database file.
    return "sqlite:///" + (tmp_path / "test.db").as_posix()


@pytest.fixture
def registry():
    return FakeEurekaClient()


@pytest.fixture
def broker():
    return InMemoryEventBroker()


@pytest.fixture
def client(database_url, registry, broker):
    with TestClient(create_app(database_url, registry, broker)) as test_client:
        yield test_client
