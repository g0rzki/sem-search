import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client():
    # A fresh application with its own in-memory store for every test.
    with TestClient(create_app()) as test_client:
        yield test_client
