"""Requests through the running API gateway. Needs Redis, Eureka, both services and the gateway."""
from conftest import GATEWAY, create_document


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
    # Keyword mode with the unique last word of the title: no other document contains it,
    # however many documents the index holds.
    unique_word = document["title"].split()[-1]
    found = client.get("/api/search", params={"q": unique_word, "mode": "keyword", "k": 5})

    assert indexed.status_code == 200
    assert indexed.headers.get("x-gateway") == GATEWAY
    assert indexed.json()["title"] == document["title"]
    assert found.status_code == 200
    assert [hit["document_id"] for hit in found.json()["results"]] == [document["id"]]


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


def test_service_docs_are_served_through_the_gateway(client):
    for service, path in [("document-service", "/documents/{document_id}"),
                          ("search-service", "/search")]:
        page = client.get(f"/swagger/{service}/docs")
        spec = client.get(f"/swagger/{service}/openapi.json")

        assert page.status_code == 200
        assert spec.headers.get("x-gateway") == GATEWAY
        assert spec.json()["servers"] == [{"url": "/api"}]
        assert path in spec.json()["paths"]
        assert "/health" not in spec.json()["paths"]
