from fastapi.testclient import TestClient

from app.main import create_app
from app.messaging import InMemoryEventBroker


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "search-service"}


def test_registry_client_follows_app_lifecycle(database_url, registry):
    with TestClient(create_app(database_url, registry, InMemoryEventBroker())) as client:
        assert registry.started and not registry.stopped
        assert client.get("/health").status_code == 200
    assert registry.stopped
