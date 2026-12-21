import pytest

DOCUMENTS = [
    {"id": 1, "title": "Dense retrieval with sentence embeddings",
     "content": "Embedding models map texts to dense vectors.", "tags": ["cs.IR"]},
    {"id": 2, "title": "Approximate nearest neighbour search with HNSW graphs",
     "content": "HNSW graphs find close vectors quickly.", "tags": ["cs.DS"]},
]


@pytest.fixture
def indexed(client, encoder):
    for document in DOCUMENTS:
        [embedding] = encoder.encode([f"{document['title']}. {document['content']}"])
        client.app.state.repository.upsert_entry(document, embedding)
    encoder.calls.clear()
    return client


def search(client, **params):
    response = client.get("/search", params=params)
    assert response.status_code == 200
    return response.json()


def test_keyword_search_returns_ranked_hits_without_encoding_the_query(indexed, encoder):
    # The ranking itself is computed by PostgreSQL; tests/test_postgres.py checks it.
    body = search(indexed, q="vectors graphs", mode="keyword", k=1)

    assert body["query"] == "vectors graphs"
    assert body["mode"] == "keyword"
    assert body["k"] == 1
    assert body["results"] == [{"document_id": 2, "title": DOCUMENTS[1]["title"], "score": 2.0}]
    assert encoder.calls == []
    assert body["timings_ms"]["embedding"] == 0


@pytest.mark.parametrize("mode", ["hnsw", "exact"])
def test_vector_search_encodes_the_query_and_ranks_by_similarity(indexed, encoder, mode):
    body = search(indexed, q="HNSW graphs", mode=mode)

    assert encoder.calls == [["HNSW graphs"]]
    assert [hit["document_id"] for hit in body["results"]] == [2, 1]
    assert body["results"][0]["score"] > body["results"][1]["score"]


def test_default_mode_is_hnsw_and_timings_are_reported(indexed):
    body = search(indexed, q="dense vectors")

    assert body["mode"] == "hnsw"
    assert body["ef_search"] is None
    timings = body["timings_ms"]
    assert set(timings) == {"embedding", "database", "total"}
    assert 0 <= timings["embedding"] <= timings["total"]
    assert 0 <= timings["database"] <= timings["total"]


def test_ef_search_is_passed_for_hnsw_only(indexed):
    assert search(indexed, q="graphs", mode="hnsw", ef_search=40)["ef_search"] == 40

    response = indexed.get("/search", params={"q": "graphs", "mode": "exact", "ef_search": 40})
    assert response.status_code == 422
    assert response.json() == {"detail": "ef_search applies only to mode hnsw"}


def test_ef_search_smaller_than_k_is_rejected(indexed):
    response = indexed.get("/search", params={"q": "graphs", "k": 20, "ef_search": 10})

    assert response.status_code == 422
    assert response.json() == {"detail": "ef_search must be at least k"}


@pytest.mark.parametrize(
    "params, field",
    [
        ({"q": ""}, "q"),
        ({"q": "graphs", "k": 0}, "k"),
        ({"q": "graphs", "k": 51}, "k"),
        ({"q": "graphs", "mode": "semantic"}, "mode"),
        ({"q": "graphs", "ef_search": 0}, "ef_search"),
    ],
)
def test_invalid_search_parameters_return_422(client, params, field):
    response = client.get("/search", params=params)
    assert response.status_code == 422
    assert any(error["loc"] == ["query", field] for error in response.json()["detail"])
