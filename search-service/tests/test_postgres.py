"""SQL of the index on PostgreSQL with pgvector. Runs when TEST_DATABASE_URL is set."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import Base, make_database, prepare_schema
from app.main import create_app
from app.messaging import InMemoryEventBroker
from app.models import HnswSettings, SearchMode
from app.repository import IndexRepository, NotFoundError, apply_settings
from conftest import TEST_DATABASE_URL, FakeEncoder, FakeEurekaClient

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="needs TEST_DATABASE_URL with a PostgreSQL database"
)

DOCUMENTS = [
    {"id": 1, "title": "Dense retrieval with sentence embeddings",
     "content": "Embedding models map texts to dense vectors.", "tags": ["cs.IR"]},
    {"id": 2, "title": "Approximate nearest neighbour search with HNSW graphs",
     "content": "HNSW graphs find close vectors quickly.", "tags": ["cs.DS"]},
    {"id": 3, "title": "Ranking documents with inverted indexes",
     "content": "Keyword search maps terms to documents.", "tags": ["cs.IR"]},
]


@pytest.fixture
def database():
    engine, sessions = make_database(TEST_DATABASE_URL)
    Base.metadata.drop_all(engine)
    prepare_schema(engine)
    yield engine, sessions
    engine.dispose()


ENCODER = FakeEncoder()


def embed(text):
    return ENCODER.encode([text])[0]


@pytest.fixture
def repository(database):
    _, sessions = database
    repository = IndexRepository(sessions)
    for document in DOCUMENTS:
        repository.upsert_entry(document, embed(f"{document['title']}. {document['content']}"))
    return repository


def ids(repository, mode, query, k=10, ef_search=None):
    vector = None if mode == SearchMode.KEYWORD else embed(query)
    hits, database_ms = repository.search(mode, k, query, vector, ef_search)
    assert database_ms >= 0
    return [hit.document_id for hit in hits]


def test_schema_has_hnsw_and_full_text_indexes(database):
    engine, _ = database
    with engine.connect() as connection:
        definitions = connection.execute(
            text("SELECT indexdef FROM pg_indexes WHERE tablename = 'index_entries'")
        ).scalars().all()

    assert any("USING hnsw (embedding vector_cosine_ops)" in d for d in definitions)
    assert any("USING gin (search_text)" in d for d in definitions)


def test_entry_keeps_embedding_and_generated_search_text(repository, database):
    engine, _ = database
    changed = {**DOCUMENTS[0], "content": "Completely different words."}
    repository.upsert_entry(changed, FakeEncoder().encode(["x"])[0])

    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT vector_dims(embedding), search_text::text FROM index_entries "
                 "WHERE document_id = 1")
        ).one()

    assert row[0] == 384
    # PostgreSQL recomputes the stemmed words from the new content.
    assert "'differ'" in row[1] and "'vector'" not in row[1]
    assert repository.get_entry(1).content == "Completely different words."


def test_keyword_search_needs_one_word_and_ranks_more_matches_higher(repository):
    hits, _ = repository.search(SearchMode.KEYWORD, 10, "vectors graphs")

    # Document 2 has both words, document 1 only "vectors"; document 3 has neither.
    assert [hit.document_id for hit in hits] == [2, 1]
    assert hits[0].score > hits[1].score > 0


def test_keyword_search_uses_stemming_and_skips_stop_words(repository):
    assert ids(repository, SearchMode.KEYWORD, "graph") == [2]
    assert ids(repository, SearchMode.KEYWORD, "the and of") == []
    assert ids(repository, SearchMode.KEYWORD, "quantum") == []
    assert len(ids(repository, SearchMode.KEYWORD, "documents vectors", k=1)) == 1


@pytest.mark.parametrize("mode", [SearchMode.HNSW, SearchMode.EXACT])
def test_vector_search_returns_nearest_documents_by_cosine_similarity(repository, mode):
    query = "inverted indexes for keyword search"
    vector = embed(query)
    expected = sorted(
        DOCUMENTS,
        key=lambda d: -sum(a * b for a, b in zip(vector, embed(f"{d['title']}. {d['content']}"))),
    )

    hits, _ = repository.search(mode, 2, query, vector)

    assert [hit.document_id for hit in hits] == [d["id"] for d in expected[:2]]
    assert 0 < hits[1].score <= hits[0].score <= 1


def test_hnsw_mode_uses_the_index_and_exact_mode_scans_the_table(repository):
    vector = embed("graphs")

    hnsw = repository.query_plan(SearchMode.HNSW, 10, "graphs", vector)
    exact = repository.query_plan(SearchMode.EXACT, 10, "graphs", vector)

    assert "Index Scan using ix_index_entries_embedding_hnsw" in hnsw
    assert "Seq Scan on index_entries" in exact and "hnsw" not in exact


def test_mode_settings_apply_only_to_their_transaction(database):
    _, sessions = database
    with sessions.begin() as db:
        apply_settings(db, SearchMode.HNSW, 80)
        assert db.execute(text("SHOW hnsw.ef_search")).scalar() == "80"
        assert db.execute(text("SHOW enable_seqscan")).scalar() == "off"
    with sessions.begin() as db:
        assert db.execute(text("SHOW enable_seqscan")).scalar() == "on"


def test_hnsw_candidate_list_holds_at_least_k_rows(database):
    _, sessions = database
    with sessions.begin() as db:
        apply_settings(db, SearchMode.HNSW, None, 50)
        assert db.execute(text("SHOW hnsw.ef_search")).scalar() == "50"
    with sessions.begin() as db:
        apply_settings(db, SearchMode.HNSW, None, 10)
        assert db.execute(text("SHOW hnsw.ef_search")).scalar() == "40"


def test_removed_entry_is_not_found(repository):
    assert repository.remove_entry(3) is True
    assert repository.remove_entry(3) is False
    with pytest.raises(NotFoundError):
        repository.get_entry(3)


def test_event_is_published_after_the_entry_is_committed(database):
    _, sessions = database
    other_session = IndexRepository(sessions)
    registry = FakeEurekaClient()
    registry.response = {**DOCUMENTS[1], "status": "published"}
    seen = []

    class CheckingBroker(InMemoryEventBroker):
        def publish_many(self, routing_key, events):
            # A separate session sees only committed data.
            seen.append(other_session.get_entry(events[0]["document_id"]).document_id)
            super().publish_many(routing_key, events)

    app = create_app(TEST_DATABASE_URL, registry, CheckingBroker(), FakeEncoder())
    with TestClient(app) as client:
        assert client.post("/index/documents/2").status_code == 200

    assert seen == [2]


def test_bulk_upsert_and_remove(repository):
    changed = {**DOCUMENTS[0], "title": "Dense retrieval, second version"}
    new = {"id": 7, "title": "Learned sparse retrieval", "content": "Sparse vectors.", "tags": []}

    entries = repository.upsert_entries([changed, new], [embed("a"), embed("b")])

    assert [entry.document_id for entry in entries] == [1, 7]
    assert repository.get_entry(1).title == "Dense retrieval, second version"
    assert repository.indexed_ids() == {1, 2, 3, 7}
    assert repository.remove_entries({2, 3, 99}) == 2
    assert repository.count() == 2


def test_sync_on_postgres(database):
    registry = FakeEurekaClient()
    registry.published = [{**document, "status": "published"} for document in DOCUMENTS]
    app = create_app(TEST_DATABASE_URL, registry, InMemoryEventBroker(), FakeEncoder())
    with TestClient(app) as client:
        assert client.post("/index/sync").json()["entries"] == 3
        result = client.post("/index/sync", params={"max_documents": 1}).json()
        found = client.get("/search", params={"q": "keyword search", "mode": "exact"}).json()

    assert result["removed"] == 2 and result["entries"] == 1
    assert [hit["document_id"] for hit in found["results"]] == [1]


def test_rebuild_changes_hnsw_parameters_and_compacts_the_table(repository):
    many = [{"id": 100 + i, "title": f"Document {i}", "content": "Some words. " * 40, "tags": []}
            for i in range(300)]
    repository.upsert_entries(many, [embed(f"document {i}") for i in range(300)])
    repository.remove_entries({document["id"] for document in many})
    before = repository.stats()

    build = repository.rebuild_hnsw(HnswSettings(m=8, ef_construction=32))
    after = repository.stats()

    assert build.m == 8 and build.entries == 3 and build.build_ms >= 0
    assert after.hnsw == HnswSettings(m=8, ef_construction=32)
    assert after.table_bytes < before.table_bytes  # rows removed earlier no longer take space
    assert build.index_bytes == after.hnsw_bytes > 0 and after.gin_bytes > 0
    plan = repository.query_plan(SearchMode.HNSW, 10, "graphs", embed("graphs"))
    assert "ix_index_entries_embedding_hnsw" in plan
