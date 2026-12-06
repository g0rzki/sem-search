import pytest


def test_hnsw_index_can_be_rebuilt_with_other_parameters(client):
    response = client.post("/index/hnsw", json={"m": 8, "ef_construction": 32})

    assert response.status_code == 200
    assert response.json()["m"] == 8 and response.json()["ef_construction"] == 32
    assert client.get("/index/stats").json()["hnsw"] == {"m": 8, "ef_construction": 32}


def test_default_hnsw_parameters_are_those_of_pgvector(client):
    assert client.post("/index/hnsw", json={}).json()["m"] == 16
    assert client.get("/index/stats").json()["hnsw"] == {"m": 16, "ef_construction": 64}


@pytest.mark.parametrize(
    "body, message",
    [
        ({"m": 1}, "greater than or equal to 2"),
        ({"m": 101}, "less than or equal to 100"),
        ({"m": 32, "ef_construction": 40}, "ef_construction must be at least 2 * m"),
    ],
)
def test_invalid_hnsw_parameters_return_422(client, body, message):
    response = client.post("/index/hnsw", json=body)

    assert response.status_code == 422
    assert message in response.json()["detail"][0]["msg"]
