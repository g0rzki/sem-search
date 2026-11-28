import os

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError
from sqlalchemy import create_engine

from app.database import Base
from app.main import create_app
from app.messaging import InMemoryEventBroker

# Optional PostgreSQL database for the tests, e.g. the documents_test database from compose.yaml.
# Without it every test gets its own SQLite file.
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


class MemoryRedis:
    """Redis test double. It records TTL values but does not expire keys."""

    def __init__(self):
        self.values = {}
        self.expirations = {}
        self.down = False

    def check(self):
        if self.down:
            raise ConnectionError("Simulated outage")

    def get(self, key):
        self.check()
        return self.values.get(key)

    def set(self, key, value, ex):
        self.check()
        self.values[key] = value
        self.expirations[key] = ex

    def delete(self, key):
        self.check()
        self.values.pop(key, None)
        self.expirations.pop(key, None)

    def ping(self):
        self.check()
        return True

    def close(self):
        pass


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
    if TEST_DATABASE_URL is None:
        # Every test gets its own database file.
        return "sqlite:///" + (tmp_path / "test.db").as_posix()
    # The shared test database starts empty; the application creates the tables again.
    engine = create_engine(TEST_DATABASE_URL)
    Base.metadata.drop_all(engine)
    engine.dispose()
    return TEST_DATABASE_URL


@pytest.fixture
def broker():
    return InMemoryEventBroker()


@pytest.fixture
def make_app(database_url, broker):
    # Each call creates a new application on the same database file with an empty cache
    # and no connection to Eureka or RabbitMQ.
    return lambda: create_app(database_url, MemoryRedis(), FakeEurekaClient(), broker)


@pytest.fixture
def client(make_app):
    with TestClient(make_app()) as test_client:
        yield test_client
