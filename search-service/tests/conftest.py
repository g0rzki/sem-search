import math
import os
import re
import time
import zlib
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.embeddings import EMBEDDING_DIMENSIONS
from app.main import create_app
from app.messaging import InMemoryEventBroker
from app.models import HnswBuild, HnswSettings, IndexEntry, IndexStats, SearchHit, SearchMode
from app.repository import NotFoundError

# PostgreSQL database for tests/test_postgres.py, e.g. search_test from compose.yaml.
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


class FakeEurekaClient:
    """Eureka client test double: no network, records the lifecycle and the calls."""

    def __init__(self):
        self.started = False
        self.stopped = False
        self.response = None
        self.error = None
        self.calls = []
        # Published documents served by the list endpoint GET /documents?status=published.
        self.published = []

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

    async def do_service(self, service_name, path, return_type=None, timeout=None):
        self.calls.append((service_name, path, return_type, timeout))
        if self.error is not None:
            raise self.error
        if path.startswith("/documents?"):
            query = dict(part.split("=") for part in path.split("?", 1)[1].split("&"))
            offset, limit = int(query["offset"]), int(query["limit"])
            return self.published[offset:offset + limit]
        return self.response


class FakeEncoder:
    """Embedding model test double: hashes words into a normalised vector, so texts that
    share words are close. Records the texts it encoded."""

    def __init__(self):
        self.calls = []

    def encode(self, texts):
        self.calls.append(list(texts))
        vectors = []
        for text in texts:
            vector = [0.0] * EMBEDDING_DIMENSIONS
            for word in words(text):
                vector[zlib.crc32(word.encode()) % EMBEDDING_DIMENSIONS] += 1.0
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([value / norm for value in vector])
        return vectors


class MemoryIndexRepository:
    """Index repository test double for the API tests; the SQL itself is tested on
    PostgreSQL in tests/test_postgres.py."""

    def __init__(self):
        self.entries = {}
        self.embeddings = {}
        self.hnsw = HnswSettings()

    def get_entry(self, document_id):
        if document_id not in self.entries:
            raise NotFoundError(f"Document {document_id} is not indexed")
        return self.entries[document_id]

    def upsert_entry(self, document, embedding):
        return self.upsert_entries([document], [embedding])[0]

    def upsert_entries(self, documents, embeddings):
        entries = []
        for document, embedding in zip(documents, embeddings, strict=True):
            entry = IndexEntry(
                document_id=document["id"],
                title=document["title"],
                content=document["content"],
                tags=list(document.get("tags", [])),
                indexed_at=datetime.now(UTC),
            )
            self.entries[entry.document_id] = entry
            self.embeddings[entry.document_id] = embedding
            entries.append(entry)
        return entries

    def remove_entry(self, document_id):
        return self.remove_entries([document_id]) == 1

    def remove_entries(self, document_ids):
        removed = 0
        for document_id in list(document_ids):
            self.embeddings.pop(document_id, None)
            removed += self.entries.pop(document_id, None) is not None
        return removed

    def indexed_ids(self):
        return set(self.entries)

    def count(self):
        return len(self.entries)

    def rebuild_hnsw(self, settings):
        self.hnsw = settings
        return HnswBuild(**settings.model_dump(), build_ms=0.0, entries=self.count(),
                         index_bytes=0)

    def stats(self):
        return IndexStats(entries=self.count(), hnsw=self.hnsw, table_bytes=0, hnsw_bytes=0,
                          gin_bytes=0)

    def search(self, mode, k, query, vector=None, ef_search=None):
        started = time.perf_counter()
        hits = []
        for entry in self.entries.values():
            if mode == SearchMode.KEYWORD:
                # Number of distinct query words in the document, without stemming.
                text = f"{entry.title} {entry.content}"
                score = float(len(set(words(query)) & set(words(text))))
            else:
                # Exact cosine similarity of normalised vectors, for both vector modes.
                stored = self.embeddings[entry.document_id]
                score = sum(a * b for a, b in zip(vector, stored))
            if mode != SearchMode.KEYWORD or score > 0:
                hits.append(SearchHit(document_id=entry.document_id, title=entry.title,
                                      score=round(score, 4)))
        hits.sort(key=lambda hit: (-hit.score, hit.document_id))
        return hits[:k], (time.perf_counter() - started) * 1000


@pytest.fixture
def registry():
    return FakeEurekaClient()


@pytest.fixture
def broker():
    return InMemoryEventBroker()


@pytest.fixture
def encoder():
    return FakeEncoder()


@pytest.fixture
def repository():
    return MemoryIndexRepository()


@pytest.fixture
def make_app(registry, broker, encoder, repository):
    # No connection to Eureka, RabbitMQ or PostgreSQL and no model to load.
    return lambda **replaced: create_app(
        **{"eureka_client": registry, "event_broker": broker, "encoder": encoder,
           "repository": repository, **replaced}
    )


@pytest.fixture
def client(make_app):
    with TestClient(make_app()) as test_client:
        yield test_client
