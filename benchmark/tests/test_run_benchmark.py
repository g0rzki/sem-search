import io
import json
import zlib

import httpx
import pytest

import run_benchmark


class FakeApi:
    """The gateway endpoints used by the benchmark, with documents 1..n."""

    def __init__(self, documents=30):
        self.published = list(range(1, documents + 1))
        self.indexed = list(self.published)
        self.calls = []

    def ranking(self, query):
        return sorted(self.indexed, key=lambda number: zlib.crc32(f"{query}:{number}".encode()))

    def handler(self, request):
        path, params = request.url.path, dict(request.url.params)
        self.calls.append((request.method, path, params, request.content))
        if path == "/api/search":
            ranking = self.ranking(params["q"])
            k = int(params["k"])
            hits = ranking[:k]
            if params["mode"] == "hnsw" and int(params.get("ef_search", 40)) < 40:
                hits = ranking[1:k + 1]  # misses one true neighbour
            if params["mode"] == "keyword":
                hits = ranking[-k:]
            return httpx.Response(200, json={
                "results": [{"document_id": number, "title": f"T{number}", "score": 0.5}
                            for number in hits],
                "timings_ms": {"embedding": 2.0, "database": 3.0, "total": 6.0},
            })
        if path == "/api/index/sync":
            limit = int(params["max_documents"]) if "max_documents" in params else None
            self.indexed = self.published[:limit]
            return httpx.Response(200, json={"remaining": 0})
        if path == "/api/index/hnsw":
            settings = json.loads(request.content)
            return httpx.Response(200, json={**settings, "build_ms": 12.5,
                                             "entries": len(self.indexed), "index_bytes": 800})
        if path == "/api/index/stats":
            return httpx.Response(200, json={"gin_bytes": 100, "table_bytes": 900})
        if path == "/api/documents":
            offset, limit = int(params["offset"]), int(params["limit"])
            return httpx.Response(200, json=[
                {"id": number, "title": f"Title {number}"}
                for number in self.published[offset:offset + limit]
            ])
        number = int(path.rsplit("/", 1)[1])
        return httpx.Response(200, json={"id": number, "title": f"Title {number}",
                                         "content": f"Abstract {number}"})

    def client(self):
        return httpx.Client(base_url="http://gateway", transport=httpx.MockTransport(self.handler))


def queries(count):
    return [{"query_id": f"q{number}", "source": "manual", "query": f"query {number}"}
            for number in range(count)]


def test_measure_discards_warm_up_and_returns_medians():
    totals = iter([500.0, 1.0, 3.0, 2.0])

    def handler(request):
        total = next(totals)
        return httpx.Response(200, json={
            "results": [{"document_id": 7}],
            "timings_ms": {"embedding": total, "database": total, "total": total},
        })

    with httpx.Client(base_url="http://x", transport=httpx.MockTransport(handler)) as client:
        ids, timing = run_benchmark.measure(client, "/search", {"q": "a"}, repeats=3)

    assert ids == [7]
    assert timing["total_ms"] == 2.0
    assert timing["embedding_ms"] == 2.0
    assert timing["client_ms"] >= 0
    assert timing["overhead_ms"] == pytest.approx(timing["client_ms"] - 2.0, abs=50)


def test_recall_at_k():
    assert run_benchmark.recall_at_k([1, 2, 3, 9], [1, 2, 3, 4]) == 0.75
    assert run_benchmark.recall_at_k([4, 3, 2, 1], [1, 2, 3, 4]) == 1.0
    assert run_benchmark.recall_at_k([], []) is None


def test_recall_rebuilds_the_index_for_each_m_and_compares_with_exact_search():
    api = FakeApi()

    with api.client() as client:
        rows, builds = run_benchmark.run_recall(client, queries(2), repeats=1, m_values=[8, 32],
                                                ef_values=[10, 80], out=io.StringIO())

    assert [(row["mode"], row["m"], row["ef_search"]) for row in rows[:2]] == [
        ("exact", "", ""), ("exact", "", "")]
    hnsw = {(row["m"], row["ef_search"], row["query_id"]): row["recall_at_10"]
            for row in rows[2:]}
    assert len(hnsw) == 8
    assert {value for (m, ef, _), value in hnsw.items() if ef == 10} == {0.9}
    assert {value for (m, ef, _), value in hnsw.items() if ef == 80} == {1.0}
    assert [build["m"] for build in builds] == [8, 32]
    assert builds[0] == {"experiment": "recall", "entries": 30, "m": 8, "ef_construction": 64,
                         "build_ms": 12.5, "hnsw_bytes": 800, "gin_bytes": 100,
                         "table_bytes": 900}
    rebuilds = [json.loads(call[3]) for call in api.calls if call[1] == "/api/index/hnsw"]
    assert rebuilds[-1] == {"m": 16, "ef_construction": 64}


def test_scale_goes_from_the_largest_size_and_restores_the_collection():
    api = FakeApi()

    with api.client() as client:
        rows, builds = run_benchmark.run_scale(client, queries(1), repeats=1, sizes=[10, 20, 5],
                                               out=io.StringIO())

    syncs = [call[2].get("max_documents") for call in api.calls if call[1] == "/api/index/sync"]
    assert syncs == ["20", "10", "5", None]
    assert [build["entries"] for build in builds] == [20, 10, 5]
    assert [(row["documents"], row["mode"]) for row in rows[:3]] == [
        (20, "hnsw"), (20, "exact"), (20, "keyword")]
    assert len(rows) == 9
    assert api.indexed == api.published


def test_title_queries_use_documents_with_the_lowest_ids():
    api = FakeApi(documents=700)

    with api.client() as client:
        first = run_benchmark.title_queries(client, count=4, pool=600, seed=42)
        again = run_benchmark.title_queries(client, count=4, pool=600, seed=42)

    assert first == again
    assert all(int(query["query_id"][1:]) <= 600 for query in first)
    assert first[0]["query"] == f"Title {first[0]['query_id'][1:]}"
    pages = [call[2] for call in api.calls if call[1] == "/api/documents"][:2]
    assert pages == [{"status": "published", "limit": "500", "offset": "0"},
                     {"status": "published", "limit": "100", "offset": "500"}]


def test_pool_keeps_given_judgments_and_lists_documents_by_id():
    api = FakeApi()

    with api.client() as client:
        ranks, judgments = run_benchmark.run_pool(client, queries(1), judged={})
        top = ranks[0]["document_id"]
        _, again = run_benchmark.run_pool(client, queries(1), judged={("q0", top): "1"})

    assert len(ranks) == 30
    ids = [row["document_id"] for row in judgments]
    # hnsw and exact give the same 10, keyword 10 others.
    assert ids == sorted(ids) and len(ids) == 20
    assert judgments[0]["content"] == f"Abstract {ids[0]}"
    assert {row["relevant"] for row in judgments} == {""}
    assert [row["relevant"] for row in again if row["document_id"] == top] == ["1"]


def test_precision_divides_relevant_documents_by_ten_for_every_query_and_mode():
    ranks = [{"query_id": "q1", "mode": "hnsw", "rank": "1", "document_id": "5"},
             {"query_id": "q1", "mode": "hnsw", "rank": "2", "document_id": "6"},
             {"query_id": "q1", "mode": "keyword", "rank": "1", "document_id": "7"}]
    judgments = [{"query_id": "q1", "document_id": "5", "relevant": "1"},
                 {"query_id": "q1", "document_id": "6", "relevant": "0"}]

    assert run_benchmark.precision(ranks, judgments, ["q1"]) == [
        {"query_id": "q1", "mode": "hnsw", "relevant": 1, "unjudged": 0,
         "precision_at_10": 0.1},
        # No results: precision 0, not a missing row.
        {"query_id": "q1", "mode": "exact", "relevant": 0, "unjudged": 0,
         "precision_at_10": 0.0},
        {"query_id": "q1", "mode": "keyword", "relevant": 0, "unjudged": 1,
         "precision_at_10": 0.0},
    ]


def test_overhead_measures_both_targets_for_each_query():
    api = FakeApi()

    with api.client() as gateway, api.client() as direct:
        rows = run_benchmark.run_overhead({"gateway": (gateway, "/api/search"),
                                           "direct": (direct, "/api/search")},
                                          queries(2), repeats=1)

    assert [(row["query_id"], row["target"]) for row in rows] == [
        ("q0", "gateway"), ("q0", "direct"), ("q1", "gateway"), ("q1", "direct")]
    assert all(row["total_ms"] == 6.0 for row in rows)


def test_main_writes_csv_files(tmp_path, monkeypatch):
    api = FakeApi()
    client = httpx.Client
    monkeypatch.setattr(run_benchmark.httpx, "Client", lambda **kwargs: client(
        base_url=kwargs["base_url"], transport=httpx.MockTransport(api.handler)))
    query_file = tmp_path / "queries.json"
    query_file.write_text(json.dumps([{"id": "q01", "text": "vectors"}]))

    run_benchmark.main(["scale", "--queries", str(query_file), "--results", str(tmp_path),
                        "--titles", "2", "--repeats", "1"])

    lines = (tmp_path / "scale.csv").read_text().splitlines()
    assert lines[0] == ("query_id,source,query,documents,mode,client_ms,total_ms,"
                        "embedding_ms,database_ms,overhead_ms")
    assert len(lines) == 1 + 4 * 3 * 3
    assert len((tmp_path / "scale_builds.csv").read_text().splitlines()) == 1 + 4
