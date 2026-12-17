import os
import random
import string

import httpx
import pytest

GATEWAY = "api-gateway"


@pytest.fixture
def client():
    base_url = os.getenv("GATEWAY_URL", "http://127.0.0.1:8080")
    with httpx.Client(base_url=base_url, timeout=10.0, trust_env=False) as http:
        yield http


def create_document(client, status=None):
    # A unique last word (letters only, so the text parser keeps it whole). The tests can be
    # repeated on the same database and the word finds only this document.
    unique_word = "".join(random.choices(string.ascii_lowercase, k=12))
    title = f"Gateway test {unique_word}"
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
