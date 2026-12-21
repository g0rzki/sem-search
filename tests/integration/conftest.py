import os
import random
import string

import httpx
import pytest

GATEWAY = "api-gateway"
BASE_URL = os.getenv("GATEWAY_URL", "http://127.0.0.1:8080")
# Documents created by the tests, archived when the test run ends.
created_ids = []


@pytest.fixture
def client():
    with httpx.Client(base_url=BASE_URL, timeout=10.0, trust_env=False) as http:
        yield http


@pytest.fixture(scope="session", autouse=True)
def archive_created_documents():
    yield
    # Archiving goes through the API like any author's change; the sync removes the
    # archived documents from the index. A failure here does not fail the tests.
    try:
        with httpx.Client(base_url=BASE_URL, timeout=60.0, trust_env=False) as http:
            for document_id in created_ids:
                http.patch(f"/api/documents/{document_id}/status", json={"status": "archived"})
            if created_ids:
                http.post("/api/index/sync")
    except httpx.HTTPError:
        pass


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
    created_ids.append(document["id"])
    if status is not None:
        changed = client.patch(f"/api/documents/{document['id']}/status", json={"status": status})
        assert changed.status_code == 200
        document = changed.json()
    return document
