import pytest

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


def test_list_and_get_seeded_documents(client):
    documents = all_documents(client)
    assert [doc["id"] for doc in documents] == [1, 2, 3]
    assert [doc["status"] for doc in documents] == ["draft", "published", "archived"]

    response = client.get("/documents/2")
    assert response.status_code == 200
    assert response.json() == documents[1]
    assert set(response.json()) == {"id", "title", "content", "tags", "status"}


def test_missing_document_returns_404(client):
    response = client.get("/documents/999")
    assert response.status_code == 404
    assert "999" in response.json()["detail"]


def test_create_then_read(client):
    response = client.post("/documents", json=NEW_DOCUMENT)
    assert response.status_code == 201
    created = response.json()
    assert created == {**NEW_DOCUMENT, "id": 4, "status": "draft"}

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
