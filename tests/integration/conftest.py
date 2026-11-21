import os
import uuid

import httpx
import pytest

GATEWAY = "api-gateway"


@pytest.fixture
def client():
    base_url = os.getenv("GATEWAY_URL", "http://127.0.0.1:8080")
    with httpx.Client(base_url=base_url, timeout=10.0, trust_env=False) as http:
        yield http


def create_document(client, status=None):
    # A unique title, so the tests can be repeated on the same database.
    title = f"Gateway test {uuid.uuid4().hex[:8]}"
    body = {"title": title, "content": "Text used by the gateway tests.", "tags": ["test"]}
    created = client.post("/api/documents", json=body)
    assert created.status_code == 201
    assert created.headers.get("x-gateway") == GATEWAY
    document = created.json()
    if status is not None:
        changed = client.patch(f"/api/documents/{document['id']}/status", json={"status": status})
        assert changed.status_code == 200
        document = changed.json()
    return document
