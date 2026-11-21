import pytest
from fastapi.testclient import TestClient

NEW_DOCUMENT = {
    "title": "Hybrid search with keyword and vector scores",
    "content": "Combining a keyword score with a vector similarity score can find relevant "
    "documents that either method misses alone.",
    "tags": ["cs.IR"],
}


def all_documents(client) -> list[dict]:
    response = client.get("/documents")
    assert response.status_code == 200
    return response.json()


def change_status(client, document_id: int, new_status: str):
    return client.patch(f"/documents/{document_id}/status", json={"status": new_status})


def test_list_and_get_seeded_documents(client):
    documents = all_documents(client)
    assert [doc["id"] for doc in documents] == [1, 2, 3]
    assert [doc["status"] for doc in documents] == ["draft", "published", "archived"]

    response = client.get("/documents/2")
    assert response.status_code == 200
    assert response.json() == documents[1]
    assert set(response.json()) == {"id", "title", "content", "tags", "status", "indexed_at"}


def test_missing_document_returns_404(client):
    response = client.get("/documents/999")
    assert response.status_code == 404
    assert "999" in response.json()["detail"]

    response = change_status(client, 999, "published")
    assert response.status_code == 404
    assert "999" in response.json()["detail"]


def test_create_then_read(client):
    response = client.post("/documents", json=NEW_DOCUMENT)
    assert response.status_code == 201
    created = response.json()
    assert created == {**NEW_DOCUMENT, "id": 4, "status": "draft", "indexed_at": None}

    stored = client.get("/documents/4")
    assert stored.status_code == 200
    assert stored.json() == created
    assert len(all_documents(client)) == 4


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({**NEW_DOCUMENT, "title": "   "}, "title"),  # only whitespace
        ({"title": NEW_DOCUMENT["title"]}, "content"),  # required field missing
        ({**NEW_DOCUMENT, "status": "published"}, "status"),  # status is set by the service
    ],
)
def test_invalid_document_is_rejected_without_changing_state(client, payload, field):
    before = all_documents(client)
    response = client.post("/documents", json=payload)
    assert response.status_code == 422
    assert any(error["loc"] == ["body", field] for error in response.json()["detail"])
    assert all_documents(client) == before


def test_duplicate_title_is_rejected_without_changing_state(client):
    before = all_documents(client)
    duplicate = {**NEW_DOCUMENT, "title": "  approximate NEAREST neighbour search with HNSW graphs"}
    response = client.post("/documents", json=duplicate)
    assert response.status_code == 409
    assert "already exists" in response.json()["detail"]
    assert all_documents(client) == before


# Business rule: document lifecycle. Document 1 starts as draft, 2 as published, 3 as archived.


@pytest.mark.parametrize(
    "steps",
    [
        ["published", "archived"],
        ["archived"],
        ["draft"],  # setting the current status again is allowed
    ],
)
def test_allowed_transitions_are_visible_in_next_read(client, steps):
    for new_status in steps:
        response = change_status(client, 1, new_status)
        assert response.status_code == 200
        assert response.json()["status"] == new_status
        assert client.get("/documents/1").json()["status"] == new_status


@pytest.mark.parametrize(
    ("document_id", "new_status"),
    [
        (3, "published"),  # archived document cannot be published again
        (3, "draft"),
        (2, "draft"),  # published document cannot go back to draft
    ],
)
def test_forbidden_transition_is_rejected_without_changing_state(client, document_id, new_status):
    before = all_documents(client)
    current_status = before[document_id - 1]["status"]
    response = change_status(client, document_id, new_status)
    assert response.status_code == 409
    assert f"from '{current_status}' to '{new_status}'" in response.json()["detail"]
    assert all_documents(client) == before


def test_unknown_status_is_rejected_without_changing_state(client):
    before = all_documents(client)
    response = change_status(client, 1, "deleted")
    assert response.status_code == 422
    assert any(error["loc"] == ["body", "status"] for error in response.json()["detail"])
    assert all_documents(client) == before


# Search-service will read published documents page by page.


def test_filter_and_pagination(client):
    published = client.get("/documents", params={"status": "published"})
    assert published.status_code == 200
    assert [doc["id"] for doc in published.json()] == [2]

    page = client.get("/documents", params={"limit": 2, "offset": 1})
    assert page.status_code == 200
    assert [doc["id"] for doc in page.json()] == [2, 3]

    empty = client.get("/documents", params={"offset": 10})
    assert empty.status_code == 200
    assert empty.json() == []

    assert client.get("/documents", params={"limit": 0}).status_code == 422
    assert client.get("/documents", params={"status": "deleted"}).status_code == 422


def test_data_survives_new_app_instance(make_app):
    with TestClient(make_app()) as first:
        assert first.post("/documents", json=NEW_DOCUMENT).status_code == 201
        assert change_status(first, 1, "published").status_code == 200

    # A new instance on the same database file: changes are read from the database,
    # and the initial data does not overwrite them.
    with TestClient(make_app()) as second:
        assert len(all_documents(second)) == 4
        assert second.get("/documents/4").json()["title"] == NEW_DOCUMENT["title"]
        assert second.get("/documents/1").json()["status"] == "published"


# Cache of document details (cache-aside in Redis).


def test_second_read_comes_from_cache(client, monkeypatch):
    repository = client.app.state.repository
    reads = []
    original_get = repository.get_document

    def counted_get(document_id):
        reads.append(document_id)
        return original_get(document_id)

    monkeypatch.setattr(repository, "get_document", counted_get)
    first = client.get("/documents/2")
    second = client.get("/documents/2")
    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"
    assert second.json() == first.json()
    assert reads == [2]
    cache = client.app.state.cache
    assert client.app.state.redis.expirations[cache.key(2)] == cache.ttl


def test_status_change_invalidates_cached_document(client):
    assert client.get("/documents/1").headers["X-Cache"] == "MISS"
    assert client.get("/documents/1").headers["X-Cache"] == "HIT"
    assert change_status(client, 1, "published").status_code == 200

    response = client.get("/documents/1")
    assert response.headers["X-Cache"] == "MISS"
    assert response.json()["status"] == "published"


def test_redis_outage_does_not_block_reads_or_writes(client):
    client.app.state.redis.down = True

    response = client.get("/documents/1")
    assert response.status_code == 200
    assert response.headers["X-Cache"] == "BYPASS"

    assert change_status(client, 1, "published").status_code == 200
    response = client.get("/documents/1")
    assert response.headers["X-Cache"] == "BYPASS"
    assert response.json()["status"] == "published"


def test_failed_invalidation_can_leave_old_value_until_ttl(client):
    redis = client.app.state.redis
    assert client.get("/documents/1").headers["X-Cache"] == "MISS"
    redis.down = True
    assert change_status(client, 1, "published").status_code == 200
    redis.down = False

    # Known limitation: the old copy stays until it expires, the database has the change.
    cached = client.get("/documents/1")
    assert cached.headers["X-Cache"] == "HIT"
    assert cached.json()["status"] == "draft"
    published = client.get("/documents", params={"status": "published"}).json()
    assert 1 in [doc["id"] for doc in published]
