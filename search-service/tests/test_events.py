from datetime import datetime
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.messaging import InMemoryEventBroker

PUBLISHED = {
    "id": 2,
    "title": "Approximate nearest neighbour search with HNSW graphs",
    "content": "Hierarchical navigable small world graphs find close vectors quickly.",
    "tags": ["cs.DS", "cs.IR"],
    "status": "published",
}


def test_indexing_publishes_document_indexed_event(client, registry, broker):
    registry.response = PUBLISHED

    entry = client.post("/index/documents/2").json()

    assert len(broker.published) == 1
    routing_key, event = broker.published[0]
    assert routing_key == "document.indexed"
    assert event["event_type"] == "DocumentIndexed"
    assert event["event_id"].startswith("evt-")
    assert event["document_id"] == 2
    assert datetime.fromisoformat(event["indexed_at"]) == datetime.fromisoformat(
        entry["indexed_at"]
    )
    assert datetime.fromisoformat(event["occurred_at"]).tzinfo is not None


@pytest.mark.parametrize(
    "response, error, status",
    [
        ({**PUBLISHED, "status": "draft"}, None, 409),
        (None, HTTPError("http://localhost:8101/documents/2", 404, "error", None, None), 404),
    ],
)
def test_rejected_indexing_publishes_nothing(client, registry, broker, response, error, status):
    registry.response, registry.error = response, error

    assert client.post("/index/documents/2").status_code == status
    assert broker.published == []


def test_broker_outage_returns_503_and_keeps_index_unchanged(database_url, registry):
    registry.response = PUBLISHED
    with TestClient(create_app(database_url, registry, InMemoryEventBroker(down=True))) as client:
        response = client.post("/index/documents/2")

        assert response.status_code == 503
        assert response.json() == {"detail": "Message broker is unavailable"}
        assert client.get("/index/documents/2").status_code == 404
