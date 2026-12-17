"""Measures the search modes of SemSearch through its HTTP API.

recall:    recall@10 of HNSW against the exact search for each m and ef_search.
scale:     latency of the three modes for each collection size, HNSW build time and sizes.
pool:      top-10 of the three modes for the manual queries, written out for relevance judgments.
precision: precision@10 of each mode from the relevance judgments (no requests).
overhead:  time measured by the client against the time reported by search-service,
           through the gateway and directly.

Every query is sent once to warm up and then --repeats times; a row holds the medians.
"""
import argparse
import csv
import json
import random
import statistics
import sys
import time
from pathlib import Path

import httpx

K = 10
M_VALUES = [8, 16, 32]
EF_SEARCH_VALUES = [10, 20, 40, 80, 160]
SIZES = [20000, 10000, 5000, 1000]
MODES = ["hnsw", "exact", "keyword"]
DEFAULT_HNSW = {"m": 16, "ef_construction": 64}
HERE = Path(__file__).resolve().parent


def get_json(client: httpx.Client, path: str, params: dict | None = None):
    response = client.get(path, params=params)
    response.raise_for_status()
    return response.json()


def manual_queries(path: Path) -> list[dict]:
    queries = json.loads(path.read_text(encoding="utf-8"))
    return [{"query_id": query["id"], "source": "manual", "query": query["text"]}
            for query in queries]


def title_queries(client: httpx.Client, count: int, pool: int, seed: int) -> list[dict]:
    """Titles of `count` documents drawn from the `pool` published documents with the lowest
    ids, so every query has its document in each collection size."""
    documents = []
    while len(documents) < pool:
        page = get_json(client, "/api/documents", {
            "status": "published", "limit": min(500, pool - len(documents)),
            "offset": len(documents),
        })
        if not page:
            break
        documents += page
    chosen = random.Random(seed).sample(documents, min(count, len(documents)))
    return [{"query_id": f"t{document['id']}", "source": "title", "query": document["title"]}
            for document in chosen]


def median(values) -> float:
    return round(statistics.median(values), 3)


def measure(client: httpx.Client, path: str, params: dict, repeats: int) -> tuple[list, dict]:
    """Sends one warm-up request and `repeats` measured ones. Returns the document ids of the
    last response and the median timings in milliseconds."""
    runs = []
    for _ in range(repeats + 1):
        started = time.perf_counter()
        response = client.get(path, params=params)
        client_ms = (time.perf_counter() - started) * 1000
        response.raise_for_status()
        runs.append((client_ms, response.json()))
    runs = runs[1:]
    timings = [body["timings_ms"] for _, body in runs]
    return [hit["document_id"] for hit in runs[-1][1]["results"]], {
        "client_ms": median(client_ms for client_ms, _ in runs),
        "total_ms": median(timing["total"] for timing in timings),
        "embedding_ms": median(timing["embedding"] for timing in timings),
        "database_ms": median(timing["database"] for timing in timings),
        # Time outside the request handler: HTTP, serialisation and the gateway if used.
        "overhead_ms": median(ms - body["timings_ms"]["total"] for ms, body in runs),
    }


def recall_at_k(found: list, truth: list) -> float | None:
    if not truth:
        return None
    return round(len(set(found) & set(truth)) / len(truth), 4)


def search(client, query: dict, repeats: int, **params) -> tuple[list, dict]:
    return measure(client, "/api/search", {"q": query["query"], "k": K, **params}, repeats)


def rebuild(client: httpx.Client, settings: dict, experiment: str) -> dict:
    response = client.post("/api/index/hnsw", json=settings)
    response.raise_for_status()
    build = response.json()
    stats = get_json(client, "/api/index/stats")
    return {"experiment": experiment, "entries": build["entries"], "m": build["m"],
            "ef_construction": build["ef_construction"], "build_ms": build["build_ms"],
            "hnsw_bytes": build["index_bytes"], "gin_bytes": stats["gin_bytes"],
            "table_bytes": stats["table_bytes"]}


def sync(client: httpx.Client, max_documents: int | None) -> None:
    """Brings the index to the published documents with the lowest ids (all without a limit)."""
    params = {"batch": 500}
    if max_documents is not None:
        params["max_documents"] = max_documents
    while True:
        response = client.post("/api/index/sync", params=params)
        response.raise_for_status()
        if response.json()["remaining"] == 0:
            return


def run_recall(client, queries, repeats, m_values=M_VALUES, ef_values=EF_SEARCH_VALUES,
               out=sys.stderr) -> tuple[list, list]:
    rows, truth = [], {}
    print("exact search", file=out)
    for query in queries:
        ids, timing = search(client, query, repeats, mode="exact")
        truth[query["query_id"]] = ids
        rows.append({**query, "mode": "exact", "m": "", "ef_search": "",
                     "recall_at_10": recall_at_k(ids, ids), **timing})
    builds = []
    for m in m_values:
        builds.append(rebuild(client, {**DEFAULT_HNSW, "m": m}, "recall"))
        for ef_search in ef_values:
            print(f"hnsw m={m} ef_search={ef_search}", file=out)
            for query in queries:
                ids, timing = search(client, query, repeats, mode="hnsw", ef_search=ef_search)
                rows.append({**query, "mode": "hnsw", "m": m, "ef_search": ef_search,
                             "recall_at_10": recall_at_k(ids, truth[query["query_id"]]),
                             **timing})
    # Leaves the index with the default settings.
    rebuild(client, DEFAULT_HNSW, "recall")
    return rows, builds


def run_scale(client, queries, repeats, sizes=SIZES, out=sys.stderr) -> tuple[list, list]:
    """From the largest size down, so each step only removes entries from the index."""
    rows, builds = [], []
    for size in sorted(sizes, reverse=True):
        sync(client, size)
        build = rebuild(client, DEFAULT_HNSW, "scale")
        builds.append(build)
        print(f"{build['entries']} documents", file=out)
        for mode in MODES:
            for query in queries:
                _, timing = search(client, query, repeats, mode=mode)
                rows.append({**query, "documents": build["entries"], "mode": mode, **timing})
    print("restoring the whole collection", file=out)
    sync(client, None)
    rebuild(client, DEFAULT_HNSW, "scale")
    return rows, builds


def run_pool(client, queries, judged: dict) -> tuple[list, list]:
    """Top-10 of every mode and one row per query and document to judge. The rows are sorted
    by document id, so the judge does not see which mode found a document or at which rank.
    Judgments already given (`judged`) are kept."""
    ranks, pairs = [], {}
    for query in queries:
        for mode in MODES:
            body = get_json(client, "/api/search", {"q": query["query"], "mode": mode, "k": K})
            for rank, hit in enumerate(body["results"], start=1):
                ranks.append({"query_id": query["query_id"], "mode": mode, "rank": rank,
                              "document_id": hit["document_id"]})
                pairs[(query["query_id"], hit["document_id"])] = query["query"]
    documents, judgments = {}, []
    for (query_id, document_id), text in sorted(pairs.items()):
        if document_id not in documents:
            documents[document_id] = get_json(client, f"/api/documents/{document_id}")
        judgments.append({
            "query_id": query_id, "query": text, "document_id": document_id,
            "title": documents[document_id]["title"],
            "content": documents[document_id]["content"],
            "relevant": judged.get((query_id, document_id), ""),
        })
    return ranks, judgments


def precision(ranks: list, judgments: list, query_ids: list) -> list:
    """precision@10 per query and mode: relevant documents in the top 10 divided by 10, also
    when a mode found fewer than 10. A document without a judgment counts as not relevant and
    is reported in `unjudged`."""
    relevant = {(row["query_id"], int(row["document_id"])): row["relevant"]
                for row in judgments}
    totals = {(query_id, mode): {"query_id": query_id, "mode": mode, "relevant": 0,
                                 "unjudged": 0}
              for query_id in query_ids for mode in MODES}
    for row in ranks:
        total = totals[(row["query_id"], row["mode"])]
        value = relevant.get((row["query_id"], int(row["document_id"])), "")
        total["relevant"] += value == "1"
        total["unjudged"] += value not in ("0", "1")
    return [{**total, "precision_at_10": round(total["relevant"] / K, 2)}
            for total in totals.values()]


def run_overhead(targets: dict, queries, repeats) -> list:
    """`targets` maps a name to a client and the search path it uses."""
    rows = []
    for query in queries:
        # Both targets right after each other, so a slower moment affects both.
        for name, (client, path) in targets.items():
            _, timing = measure(client, path, {"q": query["query"], "mode": "hnsw", "k": K},
                                repeats)
            rows.append({**query, "target": name, "mode": "hnsw", **timing})
    return rows


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} rows written to {path}", file=sys.stderr)


def run_command(args) -> None:
    results = args.results
    manual = manual_queries(args.queries)
    # Long timeout: rebuilding the index and synchronising take seconds to minutes.
    with httpx.Client(base_url=args.gateway, timeout=300.0, trust_env=False) as client:
        if args.command == "pool":
            judged = {(row["query_id"], int(row["document_id"])): row["relevant"]
                      for row in read_csv(args.judgments)}
            ranks, judgments = run_pool(client, manual, judged)
            write_csv(results / "pool.csv", ranks)
            write_csv(args.judgments, judgments)
            return
        queries = manual + title_queries(client, args.titles, args.title_pool, args.seed)
        if args.command == "recall":
            rows, builds = run_recall(client, queries, args.repeats)
        elif args.command == "scale":
            rows, builds = run_scale(client, queries, args.repeats)
        else:
            with httpx.Client(base_url=args.service, timeout=30.0, trust_env=False) as direct:
                rows = run_overhead({"gateway": (client, "/api/search"),
                                     "direct": (direct, "/search")}, queries, args.repeats)
            builds = []
    write_csv(results / f"{args.command}.csv", rows)
    if builds:
        write_csv(results / f"{args.command}_builds.csv", builds)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["recall", "scale", "pool", "precision", "overhead"])
    parser.add_argument("--gateway", default="http://127.0.0.1:8080")
    parser.add_argument("--service", default="http://127.0.0.1:8102",
                        help="search-service without the gateway (overhead)")
    parser.add_argument("--queries", type=Path, default=HERE / "queries.json")
    parser.add_argument("--judgments", type=Path, default=HERE / "judgments.csv")
    parser.add_argument("--results", type=Path, default=HERE / "results")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--titles", type=int, default=180, help="title queries added")
    parser.add_argument("--title-pool", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    if args.command == "precision":
        query_ids = [query["query_id"] for query in manual_queries(args.queries)]
        write_csv(args.results / "precision.csv", precision(
            read_csv(args.results / "pool.csv"), read_csv(args.judgments), query_ids))
        return

    try:
        run_command(args)
    except httpx.HTTPStatusError as exc:
        sys.exit(f"{exc.request.method} {exc.request.url} failed with "
                 f"{exc.response.status_code}: {exc.response.text}")
    except httpx.TransportError as exc:
        sys.exit(f"Request to {exc.request.url} failed: {exc}")


if __name__ == "__main__":
    main()
