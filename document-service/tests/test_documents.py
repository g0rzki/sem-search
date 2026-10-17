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
