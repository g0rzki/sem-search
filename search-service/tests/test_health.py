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


def test_docs_behind_the_gateway_send_requests_through_the_api_routes(monkeypatch, make_app):
    monkeypatch.setenv("DOCS_PREFIX", "/swagger/search-service")
    with TestClient(make_app()) as client:
        page = client.get("/swagger/search-service/docs")
        spec = client.get("/swagger/search-service/openapi.json").json()

    assert page.status_code == 200
    assert "/swagger/search-service/openapi.json" in page.text
    assert spec["servers"] == [{"url": "/api"}]
    assert "/search" in spec["paths"]
