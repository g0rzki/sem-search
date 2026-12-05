from datetime import datetime
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient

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


def test_event_is_published_after_the_entry_is_saved(make_app, registry):
    registry.response = PUBLISHED
    seen = []

    class CheckingBroker(InMemoryEventBroker):
        def publish_many(self, routing_key, events):
            # The entry must already be saved; on PostgreSQL tests/test_postgres.py also
            # checks that another session sees it, so the transaction is committed.
            seen.append(app.state.repository.get_entry(events[0]["document_id"]).document_id)
            super().publish_many(routing_key, events)

    app = make_app(event_broker=CheckingBroker())
    with TestClient(app) as client:
        assert client.post("/index/documents/2").status_code == 200

    assert seen == [2]


def test_invalid_document_id_publishes_nothing(client, broker):
    assert client.post("/index/documents/abc").status_code == 422
    assert broker.published == []


def test_broker_outage_returns_503_after_commit_and_retry_sends_event(make_app, registry):
    registry.response = PUBLISHED
    broker = InMemoryEventBroker(down=True)
    with TestClient(make_app(event_broker=broker)) as client:
        response = client.post("/index/documents/2")

        assert response.status_code == 503
        assert response.json() == {"detail": "Message broker is unavailable"}
        # The event is published after the commit, so the entry is already saved.
        assert client.get("/index/documents/2").status_code == 200
        assert broker.published == []

        broker.down = False
        assert client.post("/index/documents/2").status_code == 200
        assert len(broker.published) == 1
