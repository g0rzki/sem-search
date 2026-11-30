from urllib.error import HTTPError, URLError

import pytest

PUBLISHED = {
    "id": 2,
    "title": "Approximate nearest neighbour search with HNSW graphs",
    "content": "Hierarchical navigable small world graphs find close vectors quickly.",
    "tags": ["cs.DS", "cs.IR"],
    "status": "published",
}


def http_error(code):
    return HTTPError("http://localhost:8101/documents/2", code, "error", None, None)


def test_document_missing_from_index_returns_404(client):
    response = client.get("/index/documents/1")
    assert response.status_code == 404
    assert response.json() == {"detail": "Document 1 is not indexed"}


def test_published_document_is_fetched_by_service_name_and_indexed(
    client, registry, encoder, repository
):
    registry.response = PUBLISHED

    response = client.post("/index/documents/2")

    assert response.status_code == 200
    body = response.json()
    assert body["document_id"] == 2
    assert body["title"] == PUBLISHED["title"]
    assert body["tags"] == ["cs.DS", "cs.IR"]
    assert registry.calls == [("DOCUMENT-SERVICE", "/documents/2", "json", 3)]
    assert client.get("/index/documents/2").json() == body
    # The embedding is computed from the title and the content and stored with the entry.
    assert encoder.calls == [[f"{PUBLISHED['title']}. {PUBLISHED['content']}"]]
    assert repository.embeddings[2] == encoder.encode([encoder.calls[0][0]])[0]


def test_unpublished_document_is_not_indexed(client, registry):
    registry.response = {**PUBLISHED, "status": "draft"}

    response = client.post("/index/documents/2")

    assert response.status_code == 409
    assert response.json() == {"detail": "Document 2 is not published"}
    assert client.get("/index/documents/2").status_code == 404


def test_document_no_longer_published_is_removed_from_index(client, registry):
    registry.response = PUBLISHED
    assert client.post("/index/documents/2").status_code == 200
    registry.response = {**PUBLISHED, "status": "archived"}

    response = client.post("/index/documents/2")

    assert response.status_code == 409
    assert client.get("/index/documents/2").status_code == 404
    assert client.get("/search", params={"q": "graphs"}).json()["results"] == []


@pytest.mark.parametrize(
    "error, status, detail",
    [
        (http_error(404), 404, "Document 2 does not exist"),
        (http_error(500), 502, "Document service returned an HTTP error"),
        (URLError("connection refused"), 503, "Document service is unavailable"),
        (TimeoutError(), 503, "Document service is unavailable"),
    ],
)
def test_dependency_errors_are_mapped_without_indexing(client, registry, error, status, detail):
    registry.error = error

    response = client.post("/index/documents/2")

    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert client.get("/index/documents/2").status_code == 404
    assert client.get("/health").status_code == 200
