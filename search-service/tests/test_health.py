from fastapi.testclient import TestClient


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "search-service"}


def test_registry_client_follows_app_lifecycle(make_app, registry):
    with TestClient(make_app()) as client:
        assert registry.started and not registry.stopped
        assert client.get("/health").status_code == 200
    assert registry.stopped
