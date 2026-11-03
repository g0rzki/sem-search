import pytest

DOCUMENTS = [
    {"id": 1, "title": "Dense retrieval with sentence embeddings",
     "content": "Embedding models map texts to dense vectors.", "tags": ["cs.IR"]},
    {"id": 2, "title": "Approximate nearest neighbour search with HNSW graphs",
     "content": "HNSW graphs find close vectors quickly.", "tags": ["cs.DS"]},
    {"id": 3, "title": "Ranking documents with inverted indexes",
     "content": "Keyword search maps terms to documents.", "tags": ["cs.IR"]},
]


@pytest.fixture
def indexed(client):
    for document in DOCUMENTS:
        client.app.state.repository.upsert_entry(document)
    return client


def test_keyword_search_ranks_by_share_of_matched_words(indexed):
    response = indexed.get("/search", params={"q": "Vectors graphs"})

    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "Vectors graphs"
    assert body["mode"] == "keyword"
    assert body["k"] == 10
    assert body["results"] == [
        {"document_id": 2, "title": DOCUMENTS[1]["title"], "score": 1.0},
        {"document_id": 1, "title": DOCUMENTS[0]["title"], "score": 0.5},
    ]


def test_k_limits_results_and_no_match_gives_empty_list(indexed):
    # Documents 1 and 2 both contain "vectors"; equal scores keep the order of ids.
    limited = indexed.get("/search", params={"q": "vectors", "k": 1}).json()
    assert [hit["document_id"] for hit in limited["results"]] == [1]
    assert indexed.get("/search", params={"q": "quantum"}).json()["results"] == []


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
