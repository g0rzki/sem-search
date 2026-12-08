import io
import json

import httpx

import import_arxiv


def paper(arxiv_id, title="A title", abstract=None, categories="cs.LG stat.ML"):
    abstract = abstract or f"An abstract about paper {arxiv_id} that is long enough to be kept."
    return json.dumps({"id": arxiv_id, "title": title, "abstract": abstract,
                       "categories": categories})


def test_to_document_cleans_whitespace_and_keeps_categories_as_tags():
    document = import_arxiv.to_document(json.loads(paper(
        "1", title="  Deep\n  learning  ", abstract="  " + "word " * 20 + "\n",
    )))

    assert document == {
        "arxiv_id": "1",
        "title": "Deep learning",
        "content": ("word " * 20).strip(),
        "tags": ["cs.LG", "stat.ML"],
    }


def test_to_document_leaves_out_papers_outside_limits():
    assert import_arxiv.to_document(json.loads(paper("1", categories="math.CO"))) is None
    assert import_arxiv.to_document(json.loads(paper("2", abstract="Too short."))) is None
    assert import_arxiv.to_document(json.loads(paper("3", title="x" * 201))) is None
    assert import_arxiv.to_document(json.loads(paper("4", abstract="y" * 5001))) is None


def test_sample_is_repeatable_and_ordered_by_key():
    lines = [paper(str(number), title=f"Paper {number}") for number in range(200)]

    first, counts = import_arxiv.draw_sample(lines, 20, seed=42)
    again, _ = import_arxiv.draw_sample(reversed(lines), 20, seed=42)
    other, _ = import_arxiv.draw_sample(lines, 20, seed=7)

    assert first == again
    assert first != other
    keys = [import_arxiv.sample_key(42, document["arxiv_id"]) for document in first]
    assert keys == sorted(keys)
    # The 20 smallest keys of all papers.
    smallest = sorted(range(200), key=lambda number: import_arxiv.sample_key(42, str(number)))
    assert [document["arxiv_id"] for document in first] == [str(n) for n in smallest[:20]]
    assert counts == {"read": 200, "cs": 200, "kept": 20}


def test_sample_removes_repeated_titles_and_abstracts():
    repeated = "An abstract that appears twice in the snapshot of the metadata."
    lines = [paper("1", title="Same title"), paper("2", title="SAME TITLE"),
             paper("3", title="Other", abstract=repeated),
             paper("4", title="Another", abstract=repeated)]

    documents, counts = import_arxiv.draw_sample(lines, 10, seed=42)

    assert len(documents) == 2
    assert counts["kept"] == 2


def gateway(handler):
    return httpx.Client(base_url="http://gateway", transport=httpx.MockTransport(handler))


def test_load_creates_publishes_and_skips_existing_titles():
    requests = []

    def handler(request):
        requests.append((request.method, request.url.path, json.loads(request.content)))
        if request.method == "POST":
            if json.loads(request.content)["title"] == "Old":
                return httpx.Response(409, json={"detail": "exists"})
            return httpx.Response(201, json={"id": 5})
        return httpx.Response(200, json={"id": 5, "status": "published"})

    documents = [{"arxiv_id": "1", "title": "New", "content": "c", "tags": ["cs.AI"]},
                 {"arxiv_id": "2", "title": "Old", "content": "c", "tags": []}]
    with gateway(handler) as client:
        counts = import_arxiv.load(client, documents, out=io.StringIO())

    assert counts == {"created": 1, "skipped": 1}
    assert requests == [
        ("POST", "/api/documents", {"title": "New", "content": "c", "tags": ["cs.AI"]}),
        ("PATCH", "/api/documents/5/status", {"status": "published"}),
        ("POST", "/api/documents", {"title": "Old", "content": "c", "tags": []}),
    ]


def test_index_repeats_sync_until_nothing_remains_then_consumes_events():
    remaining = [600, 0]
    events = [1000, 200, 0]
    calls = []

    def handler(request):
        calls.append((request.url.path, dict(request.url.params)))
        if request.url.path == "/api/index/sync":
            left = remaining.pop(0)
            return httpx.Response(200, json={"published": 1100, "target": 1100,
                                             "indexed": 500, "removed": 0,
                                             "remaining": left, "entries": 1100 - left})
        return httpx.Response(200, json={"consumed_messages": events.pop(0)})

    with gateway(handler) as client:
        result = import_arxiv.index(client, batch=500, max_documents=None, out=io.StringIO())

    assert result == {"entries": 1100, "events_consumed": 1200}
    assert calls[:2] == [("/api/index/sync", {"batch": "500"})] * 2
    assert calls[2:] == [("/api/documents/events/consume", {"limit": "1000"})] * 3


def test_sample_command_writes_json_lines(tmp_path, capsys):
    source = tmp_path / "snapshot.json"
    source.write_text("\n".join(paper(str(n), title=f"T {n}") for n in range(5)) + "\n")
    output = tmp_path / "data" / "sample.jsonl"

    import_arxiv.main(["sample", "--source", str(source), "--output", str(output),
                       "--size", "3"])

    lines = output.read_text().splitlines()
    assert len(lines) == 3
    assert set(json.loads(lines[0])) == {"arxiv_id", "title", "content", "tags"}
    assert json.loads(capsys.readouterr().out)["kept"] == 3
