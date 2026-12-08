"""Loads a sample of arXiv computer science abstracts into SemSearch.

sample: reads the arXiv metadata snapshot (one JSON object per line), keeps cs.* papers,
        cleans the texts and draws a fixed-seed random sample into a JSON Lines file.
load:   creates every sampled document through the gateway and publishes it.
index:  synchronises the search index and lets document-service consume the events.
"""
import argparse
import hashlib
import heapq
import json
import re
import sys
from pathlib import Path

import httpx

# Limits of document-service.
MAX_TITLE = 200
MAX_CONTENT = 5000
MAX_TAGS = 10
MIN_ABSTRACT = 50


def clean(text: str) -> str:
    """Joins the lines of a field and collapses repeated whitespace."""
    return re.sub(r"\s+", " ", text or "").strip()


def to_document(paper: dict) -> dict | None:
    """The fields SemSearch stores, or None when the paper is left out."""
    categories = (paper.get("categories") or "").split()
    if not any(category.startswith("cs.") for category in categories):
        return None
    title, abstract = clean(paper.get("title")), clean(paper.get("abstract"))
    if len(abstract) < MIN_ABSTRACT or len(abstract) > MAX_CONTENT:
        return None
    if not title or len(title) > MAX_TITLE:
        return None
    return {"arxiv_id": paper["id"], "title": title, "content": abstract,
            "tags": categories[:MAX_TAGS]}


def sample_key(seed: int, arxiv_id: str) -> int:
    # A hash of the seed and the id orders the papers randomly but repeatably.
    return int(hashlib.sha256(f"{seed}:{arxiv_id}".encode()).hexdigest(), 16)


def draw_sample(lines, size: int, seed: int) -> tuple[list[dict], dict]:
    """The `size` papers with the smallest keys, without repeated titles or abstracts.
    They are returned in key order, so the first N of the sample are a random subset too."""
    # Extra candidates replace the duplicates removed at the end.
    capacity = size + max(100, size // 20)
    # Max-heap of the smallest keys seen so far (keys are negated).
    heap, counts = [], {"read": 0, "cs": 0, "kept": 0}
    for line in lines:
        if not line.strip():
            continue
        counts["read"] += 1
        document = to_document(json.loads(line))
        if document is None:
            continue
        counts["cs"] += 1
        entry = (-sample_key(seed, document["arxiv_id"]), document["arxiv_id"], document)
        if len(heap) < capacity:
            heapq.heappush(heap, entry)
        elif entry[:2] > heap[0][:2]:
            heapq.heapreplace(heap, entry)
    chosen, titles, abstracts = [], set(), set()
    for _, _, document in sorted(heap, key=lambda entry: entry[:2], reverse=True):
        title_key = document["title"].casefold()
        if title_key in titles or document["content"] in abstracts:
            continue
        titles.add(title_key)
        abstracts.add(document["content"])
        chosen.append(document)
        if len(chosen) == size:
            break
    counts["kept"] = len(chosen)
    return chosen, counts


def load(client: httpx.Client, documents, out=sys.stderr) -> dict:
    """Creates and publishes the documents. A title that already exists is skipped, so an
    interrupted load can be started again."""
    counts = {"created": 0, "skipped": 0}
    for number, document in enumerate(documents, start=1):
        body = {key: document[key] for key in ("title", "content", "tags")}
        created = client.post("/api/documents", json=body)
        if created.status_code == 409:
            counts["skipped"] += 1
        else:
            created.raise_for_status()
            document_id = created.json()["id"]
            published = client.patch(
                f"/api/documents/{document_id}/status", json={"status": "published"}
            )
            published.raise_for_status()
            counts["created"] += 1
        if number % 1000 == 0:
            print(f"{number} documents processed", file=out)
    return counts


def index(client: httpx.Client, batch: int, max_documents: int | None, out=sys.stderr) -> dict:
    """Calls the synchronisation until nothing remains, then consumes the indexing events."""
    params = {"batch": batch}
    if max_documents is not None:
        params["max_documents"] = max_documents
    while True:
        response = client.post("/api/index/sync", params=params)
        response.raise_for_status()
        result = response.json()
        print(f"indexed {result['indexed']}, removed {result['removed']}, "
              f"remaining {result['remaining']}", file=out)
        if result["remaining"] == 0:
            break
    consumed = 0
    while True:
        response = client.post("/api/documents/events/consume", params={"limit": 1000})
        response.raise_for_status()
        messages = response.json()["consumed_messages"]
        if messages == 0:
            break
        consumed += messages
    return {"entries": result["entries"], "events_consumed": consumed}


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("sample", help="draw the sample from the arXiv snapshot")
    sample.add_argument("--source", type=Path, required=True,
                        help="arxiv-metadata-oai-snapshot.json")
    sample.add_argument("--output", type=Path, default=Path("data/sample.jsonl"))
    sample.add_argument("--size", type=int, default=20000)
    sample.add_argument("--seed", type=int, default=42)
    loader = commands.add_parser("load", help="create and publish the sampled documents")
    loader.add_argument("--input", type=Path, default=Path("data/sample.jsonl"))
    loader.add_argument("--limit", type=int, help="load only the first N documents")
    indexer = commands.add_parser("index", help="synchronise the search index")
    indexer.add_argument("--batch", type=int, default=500)
    indexer.add_argument("--max-documents", type=int)
    for command in (loader, indexer):
        command.add_argument("--gateway", default="http://127.0.0.1:8080")
    args = parser.parse_args(argv)

    if args.command == "sample":
        with args.source.open(encoding="utf-8") as lines:
            documents, counts = draw_sample(lines, args.size, args.seed)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as output:
            for document in documents:
                output.write(json.dumps(document, ensure_ascii=False) + "\n")
        print(json.dumps(counts))
        return

    # Long timeout: one synchronisation call embeds a whole batch of documents.
    with httpx.Client(base_url=args.gateway, timeout=120.0, trust_env=False) as client:
        try:
            if args.command == "load":
                with args.input.open(encoding="utf-8") as lines:
                    documents = [json.loads(line) for line in lines]
                print(json.dumps(load(client, documents[:args.limit])))
            else:
                print(json.dumps(index(client, args.batch, args.max_documents)))
        except httpx.HTTPStatusError as exc:
            sys.exit(f"{exc.request.method} {exc.request.url} failed with "
                     f"{exc.response.status_code}: {exc.response.text}")
        except httpx.TransportError as exc:
            sys.exit(f"Gateway at {args.gateway} is not reachable: {exc}")


if __name__ == "__main__":
    main()
