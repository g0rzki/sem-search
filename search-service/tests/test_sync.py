from urllib.error import URLError

from fastapi.testclient import TestClient

from app.messaging import InMemoryEventBroker


def published(count, start=1):
    return [
        {"id": i, "title": f"Document {i}", "content": f"Text of document {i}.", "tags": [],
         "status": "published"}
        for i in range(start, start + count)
    ]


def sync(client, **params):
    response = client.post("/index/sync", params=params)
    assert response.status_code == 200
    return response.json()


def test_sync_indexes_published_documents_read_page_by_page(client, registry, broker, encoder):
    registry.published = published(1200)

    result = sync(client, batch=2000)

    assert result == {"published": 1200, "target": 1200, "indexed": 1200, "removed": 0,
                      "remaining": 0, "entries": 1200}
    assert [call[1] for call in registry.calls] == [
        "/documents?status=published&limit=500&offset=0",
        "/documents?status=published&limit=500&offset=500",
        "/documents?status=published&limit=500&offset=1000",
    ]
    # One encoder call for the whole batch and one event per indexed document.
    assert len(encoder.calls) == 1 and len(encoder.calls[0]) == 1200
    assert len(broker.published) == 1200
    assert {event["document_id"] for _, event in broker.published} == set(range(1, 1201))


def test_sync_adds_at_most_batch_documents_per_call(client, registry):
    registry.published = published(5)

    first = sync(client, batch=2)
    second = sync(client, batch=2)
    third = sync(client, batch=2)

    assert [first["indexed"], second["indexed"], third["indexed"]] == [2, 2, 1]
    assert [first["remaining"], second["remaining"], third["remaining"]] == [3, 1, 0]
    assert sync(client)["indexed"] == 0


def test_sync_removes_documents_that_are_no_longer_published(client, registry, repository):
    registry.published = published(3)
    sync(client)
    registry.published = published(3)[1:]  # document 1 was archived

    result = sync(client)

    assert result["removed"] == 1 and result["entries"] == 2
    assert client.get("/index/documents/1").status_code == 404


def test_max_documents_keeps_the_lowest_ids(client, registry):
    registry.published = list(reversed(published(10)))
    sync(client)

    result = sync(client, max_documents=4)

    assert result["target"] == 4 and result["removed"] == 6 and result["entries"] == 4
    assert client.get("/index/documents/4").status_code == 200
    assert client.get("/index/documents/5").status_code == 404
    # Growing the subset again adds only the missing documents.
    assert sync(client, max_documents=6)["indexed"] == 2


def test_sync_without_document_service_changes_nothing(client, registry, repository):
    registry.published = published(2)
    sync(client)
    registry.error = URLError("connection refused")

    response = client.post("/index/sync")

    assert response.status_code == 503
    assert response.json() == {"detail": "Document service is unavailable"}
    assert repository.count() == 2


def test_broker_outage_during_sync_returns_503_after_saving(make_app, registry):
    registry.published = published(3)
    broker = InMemoryEventBroker(down=True)
    with TestClient(make_app(event_broker=broker)) as client:
        response = client.post("/index/sync")

        assert response.status_code == 503
        assert response.json() == {"detail": "Message broker is unavailable"}
        assert client.get("/index/documents/3").status_code == 200


def test_invalid_sync_parameters_return_422(client):
    assert client.post("/index/sync", params={"batch": 0}).status_code == 422
    assert client.post("/index/sync", params={"batch": 2001}).status_code == 422
    assert client.post("/index/sync", params={"max_documents": 0}).status_code == 422
