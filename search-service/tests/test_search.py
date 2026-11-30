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
        [embedding] = encoder.encode([document["title"]])
        client.app.state.repository.upsert_entry(document, embedding)
    return client


def test_keyword_search_returns_ranked_hits_from_the_index(indexed):
    # The ranking itself is computed by PostgreSQL; tests/test_postgres.py checks it.
    response = indexed.get("/search", params={"q": "vectors graphs", "k": 1})

    assert response.status_code == 200
    assert response.json() == {
        "query": "vectors graphs",
        "mode": "keyword",
        "k": 1,
        "results": [{"document_id": 2, "title": DOCUMENTS[1]["title"], "score": 2.0}],
    }


@pytest.mark.parametrize(
    "params, field",
    [
        ({"q": ""}, "q"),
        ({"q": "graphs", "k": 0}, "k"),
        ({"q": "graphs", "mode": "semantic"}, "mode"),
    ],
)
def test_invalid_search_parameters_return_422(client, params, field):
    response = client.get("/search", params=params)
    assert response.status_code == 422
    assert any(error["loc"] == ["query", field] for error in response.json()["detail"])
