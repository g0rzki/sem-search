"""Event flow through the gateway and RabbitMQ. Needs the whole system, including RabbitMQ."""
from conftest import GATEWAY, create_document


def test_indexing_event_updates_document_and_its_cache(client):
    document = create_document(client, status="published")
    path = f"/api/documents/{document['id']}"
    client.get(path)
    assert client.get(path).json()["indexed_at"] is None

    indexed = client.post(f"/api/index/documents/{document['id']}")
    assert indexed.status_code == 200

    consumed = client.post("/api/documents/events/consume")
    assert consumed.status_code == 200
    assert consumed.headers.get("x-gateway") == GATEWAY
    assert consumed.json()["unique_events_processed"] >= 1
    assert consumed.json()["documents_updated"] >= 1

    after = client.get(path)
    assert after.json()["indexed_at"] is not None
    assert after.headers.get("x-cache") in {"MISS", "BYPASS"}


def test_rejected_indexing_publishes_no_event(client):
    draft = create_document(client)

    rejected = client.post(f"/api/index/documents/{draft['id']}")
    consumed = client.post("/api/documents/events/consume")

    assert rejected.status_code == 409
    assert consumed.status_code == 200
    assert client.get(f"/api/documents/{draft['id']}").json()["indexed_at"] is None
