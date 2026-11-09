"""Requests through the running API gateway. Needs Redis, Eureka, both services and the gateway."""
import os
import uuid

import httpx
import pytest

GATEWAY = "api-gateway"


@pytest.fixture
def client():
    base_url = os.getenv("GATEWAY_URL", "http://127.0.0.1:8080")
    with httpx.Client(base_url=base_url, timeout=10.0, trust_env=False) as http:
        yield http


def create_document(client, status=None):
    # A unique title, so the tests can be repeated on the same database.
    title = f"Gateway test {uuid.uuid4().hex[:8]}"
    body = {"title": title, "content": "Text used by the gateway tests.", "tags": ["test"]}
    created = client.post("/api/documents", json=body)
    assert created.status_code == 201
    assert created.headers.get("x-gateway") == GATEWAY
    document = created.json()
    if status is not None:
        changed = client.patch(f"/api/documents/{document['id']}/status", json={"status": status})
        assert changed.status_code == 200
        document = changed.json()
    return document


def test_document_read_has_gateway_and_cache_headers(client):
    document = create_document(client)

    first = client.get(f"/api/documents/{document['id']}")
    second = client.get(f"/api/documents/{document['id']}")

    assert first.status_code == 200
    assert first.json() == document
    assert first.headers.get("x-gateway") == GATEWAY
    assert first.headers.get("x-cache") in {"MISS", "BYPASS"}
    if first.headers.get("x-cache") == "MISS":
        assert second.headers.get("x-cache") == "HIT"


def test_status_change_through_gateway_is_saved_and_invalidates_cache(client):
    document = create_document(client)
    client.get(f"/api/documents/{document['id']}")

    changed = client.patch(
        f"/api/documents/{document['id']}/status", json={"status": "published"}
    )
    after = client.get(f"/api/documents/{document['id']}")

    assert changed.status_code == 200
    assert changed.headers.get("x-gateway") == GATEWAY
    assert after.json()["status"] == "published"
    assert after.headers.get("x-cache") in {"MISS", "BYPASS"}


def test_search_service_indexes_document_fetched_from_document_service(client):
    document = create_document(client, status="published")

    indexed = client.post(f"/api/index/documents/{document['id']}")
    found = client.get("/api/search", params={"q": document["title"], "k": 50})

    assert indexed.status_code == 200
    assert indexed.headers.get("x-gateway") == GATEWAY
    assert indexed.json()["title"] == document["title"]
    assert found.status_code == 200
    assert document["id"] in [hit["document_id"] for hit in found.json()["results"]]


def test_validation_and_business_rule_errors_pass_through_gateway(client):
    blank = client.post("/api/documents", json={"title": "   ", "content": "Some text."})
    assert blank.status_code == 422
    assert blank.headers.get("x-gateway") == GATEWAY
    assert any(error["loc"] == ["body", "title"] for error in blank.json()["detail"])

    archived = create_document(client, status="archived")
    rejected = client.patch(
        f"/api/documents/{archived['id']}/status", json={"status": "published"}
    )
    assert rejected.status_code == 409
    assert rejected.headers.get("x-gateway") == GATEWAY
    assert "from 'archived' to 'published'" in rejected.json()["detail"]
    assert client.get(f"/api/documents/{archived['id']}").json()["status"] == "archived"


def test_missing_document_differs_from_missing_route(client):
    missing = client.get("/api/documents/999999")
    no_route = client.get("/internal-only")

    assert missing.status_code == 404
    assert missing.json() == {"detail": "Document 999999 does not exist"}
    assert missing.headers.get("x-gateway") == GATEWAY
    assert no_route.status_code == 404
    assert "x-gateway" not in no_route.headers
