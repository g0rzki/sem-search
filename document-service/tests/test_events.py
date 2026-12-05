import pytest

from app.messaging import InMemoryEventBroker

ROUTING_KEY = "document.indexed"


def indexed_event(event_id="evt-1", document_id=2, indexed_at="2026-11-20T18:00:00+00:00"):
    return {
        "event_id": event_id,
        "event_type": "DocumentIndexed",
        "document_id": document_id,
        "indexed_at": indexed_at,
        "occurred_at": indexed_at,
        "extra": "ignored by the consumer",
    }


def consume(client):
    response = client.post("/documents/events/consume")
    assert response.status_code == 200
    return response.json()


def test_consumed_event_updates_document_and_invalidates_cache(client, broker):
    assert client.get("/documents/2").headers["X-Cache"] == "MISS"
    cached = client.get("/documents/2")
    assert cached.headers["X-Cache"] == "HIT"
    assert cached.json()["indexed_at"] is None

    broker.publish(ROUTING_KEY, indexed_event())

    assert consume(client) == {
        "consumed_messages": 1, "unique_events_processed": 1, "documents_updated": 1
    }
    after = client.get("/documents/2")
    assert after.headers["X-Cache"] == "MISS"
    assert after.json()["indexed_at"] == "2026-11-20T18:00:00Z"


def test_repeated_event_is_applied_once(client, broker):
    broker.publish(ROUTING_KEY, indexed_event())
    broker.publish(ROUTING_KEY, indexed_event())
    broker.publish(ROUTING_KEY, indexed_event("evt-2", indexed_at="2026-11-21T09:30:00+00:00"))

    assert consume(client) == {
        "consumed_messages": 3, "unique_events_processed": 2, "documents_updated": 2
    }
    assert consume(client) == {
        "consumed_messages": 0, "unique_events_processed": 0, "documents_updated": 0
    }
    assert client.get("/documents/2").json()["indexed_at"] == "2026-11-21T09:30:00Z"


def test_older_event_does_not_move_indexed_at_back(client, broker):
    broker.publish(ROUTING_KEY, indexed_event("evt-new", indexed_at="2026-11-21T09:30:00+00:00"))
    broker.publish(ROUTING_KEY, indexed_event("evt-old", indexed_at="2026-11-20T18:00:00+00:00"))

    # Both events are new, but only the newer one changes the document.
    assert consume(client) == {
        "consumed_messages": 2, "unique_events_processed": 2, "documents_updated": 1
    }
    assert client.get("/documents/2").json()["indexed_at"] == "2026-11-21T09:30:00Z"


def test_invalid_event_stays_in_queue_and_changes_nothing(client, broker):
    broker.publish(ROUTING_KEY, {"event_type": "DocumentIndexed", "document_id": 2})

    for _ in range(2):
        response = client.post("/documents/events/consume")
        assert response.status_code == 422
        assert "returned to the queue" in response.json()["detail"]
    assert client.get("/documents/2").json()["indexed_at"] is None


def test_event_for_unknown_document_is_acknowledged_without_changes(client, broker):
    broker.publish(ROUTING_KEY, indexed_event(document_id=999))

    assert consume(client) == {
        "consumed_messages": 1, "unique_events_processed": 1, "documents_updated": 0
    }
    assert consume(client)["consumed_messages"] == 0


@pytest.mark.parametrize("broker", [InMemoryEventBroker(down=True)])
def test_broker_outage_returns_503_and_service_still_starts(client):
    # The queue cannot be declared at startup, but the service starts and answers.
    assert client.get("/health").status_code == 200
    response = client.post("/documents/events/consume")
    assert response.status_code == 503
    assert response.json() == {"detail": "Message broker is unavailable"}


def test_queue_is_bound_on_consume_after_broker_was_down_at_startup(client, broker):
    broker._bindings.clear()  # as if the broker was unavailable when the service started
    client.post("/documents/events/consume")

    broker.publish(ROUTING_KEY, indexed_event())

    assert consume(client)["unique_events_processed"] == 1


def test_consume_takes_at_most_limit_messages(client, broker):
    for number in range(60):
        broker.publish(ROUTING_KEY, indexed_event(f"evt-{number}"))

    assert consume(client)["consumed_messages"] == 50
    response = client.post("/documents/events/consume", params={"limit": 100})
    assert response.json()["consumed_messages"] == 10
    assert client.post("/documents/events/consume", params={"limit": 0}).status_code == 422
