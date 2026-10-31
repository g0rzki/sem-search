from fastapi.testclient import TestClient

from app.database import make_database


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "document-service"}


def ready(status, database, cache):
    return {"service": "document-service", "status": status, "database": database, "cache": cache}


def test_ready_reports_degraded_when_cache_is_down(client):
    assert client.get("/ready").json() == ready("ok", "ok", "ok")

    client.app.state.redis.down = True
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == ready("degraded", "ok", "down")


def test_ready_fails_when_database_is_down(client, tmp_path):
    # A database file in a missing directory cannot be opened.
    missing = "sqlite:///" + (tmp_path / "missing" / "test.db").as_posix()
    client.app.state.repository.sessions = make_database(missing)[1]

    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == ready("error", "down", "ok")


def test_registry_client_follows_app_lifecycle(make_app):
    with TestClient(make_app()) as client:
        registry = client.app.state.eureka_client
        assert registry.started and not registry.stopped
        assert client.get("/health").status_code == 200
    assert registry.stopped
