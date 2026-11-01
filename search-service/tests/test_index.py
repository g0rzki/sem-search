def test_document_missing_from_index_returns_404(client):
    response = client.get("/index/documents/1")
    assert response.status_code == 404
    assert response.json() == {"detail": "Document 1 is not indexed"}
