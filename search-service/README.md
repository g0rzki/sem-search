# Search Service

The Search Service owns the search index. It copies published documents from the Document Service, computes their embeddings and answers queries in three modes: approximate nearest-neighbour search with an HNSW index, an exact nearest-neighbour scan and keyword full-text search. It also exposes the timings and the index administration used by the benchmark. The whole system is described in the [main README](../README.md).

## Index

PostgreSQL with pgvector, database `search`, table `index_entries`: document id, copy of title, content and tags, `embedding vector(384)`, `search_text tsvector` generated from title and content (English configuration) and the indexing time. Indexes: HNSW on the embedding with `vector_cosine_ops` (default `m` = 16, `ef_construction` = 64) and GIN on `search_text`. At start-up the service creates the `vector` extension, the table and the indexes if they are missing.

Embeddings: `sentence-transformers` with `all-MiniLM-L6-v2` on the CPU, text "title. content", normalised vectors, batches of 64. The model is loaded once per process.

| Mode | SQL | Score |
|---|---|---|
| `hnsw` (default) | `ORDER BY embedding <=> :vector LIMIT :k` with sequential scans disabled and optional `hnsw.ef_search` | cosine similarity `1 - distance` |
| `exact` | the same statement with index scans disabled, so every vector is compared | cosine similarity |
| `keyword` | `plainto_tsquery('english', q)` with the words joined by OR, `search_text @@ query`, ranked by `ts_rank_cd` | `ts_rank_cd` |

The planner settings are set with `set_config(..., true)`, so they apply only to the transaction of one query.

## API

| Method | Path | Meaning | Success | Errors |
|---|---|---|---|---|
| GET | `/health` | status and name of the service | 200 | none |
| GET | `/search` | `q` (1 to 200 characters), `mode` (`hnsw`, `exact`, `keyword`), `k` (1 to 50, default 10), `ef_search` (1 to 1000, only with `hnsw`); returns the results with scores and `timings_ms` (`embedding`, `database`, `total`) | 200 | 422 |
| POST | `/index/documents/{id}` | reads the document from the Document Service, embeds and stores it (or refreshes the copy), then publishes a `DocumentIndexed` event; a document that is not published is removed from the index and gives 409 | 200 | 404, 409, 422, 502, 503 |
| GET | `/index/documents/{id}` | one index entry | 200 | 404, 422 |
| POST | `/index/sync` | reads published documents page by page, adds at most `batch` missing ones (1 to 2000, default 500), removes entries of documents that are no longer published; `max_documents` keeps only that many published documents with the lowest ids (collection sizes for the benchmark); returns `published`, `target`, `indexed`, `removed`, `remaining`, `entries` | 200 | 422, 502, 503 |
| GET | `/index/stats` | number of entries, HNSW settings, sizes of the table and of the HNSW and GIN indexes in bytes | 200 | none |
| POST | `/index/hnsw` | rebuilds the HNSW index with `{"m": 16, "ef_construction": 64}` (`m` 2 to 100, `ef_construction` 4 to 1000 and at least `2 * m`); compacts the table and times only `CREATE INDEX`; returns the settings, `build_ms`, entries and index size | 200 | 422 |

```text
GET /search?q=making+neural+networks+smaller+for+phones&mode=hnsw&k=3 -> 200
{"query": "making neural networks smaller for phones", "mode": "hnsw", "k": 3, "ef_search": null,
 "results": [{"document_id": 19581, "title": "Achieving Low Complexity Neural Decoders via Iterative Pruning", "score": 0.5194},
             {"document_id": 8866, "title": "An Image Enhancing Pattern-based Sparsity for Real-time Inference on Mobile Devices", "score": 0.4979},
             {"document_id": 5863, "title": "ProxQuant: Quantized Neural Networks via Proximal Operators", "score": 0.4861}],
 "timings_ms": {"embedding": 3.293, "database": 3.646, "total": 7.297}}
```

Calls to the Document Service go through the service registry client by name with a 3 s timeout: 404 from the Document Service gives 404, other HTTP errors 502, and an unreachable service 503. Search works on the existing index also when the Document Service is down. Events are published only after the commit; all events of one synchronisation call share one broker connection. When the broker is down the entries are stored and the call returns 503.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/search` | database of the service |
| `EMBEDDING_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | embedding model (384 dimensions) |
| `RABBITMQ_URL` | `amqp://guest:guest@127.0.0.1:5672/%2F` | broker of the indexing events |
| `EUREKA_SERVER_URL`, `SERVICE_NAME`, `SERVICE_PORT`, `INSTANCE_IP`, `INSTANCE_HOST` | `http://127.0.0.1:8761`, `SEARCH-SERVICE`, `8102`, `127.0.0.1`, `localhost` | registration in the service registry |

## Running and tests

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --port 8102
.venv/bin/python -m pytest -q          # 38 passed, 13 skipped
TEST_DATABASE_URL=postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/search_test .venv/bin/python -m pytest -q   # 51 passed
```

The first start downloads the model from Hugging Face (about 90 MB). The API tests use an in-memory index repository and a small test encoder, so they need neither PostgreSQL nor the model. The tests in `tests/test_postgres.py` run with `TEST_DATABASE_URL` on PostgreSQL with pgvector and check the query plans of the modes, ranking and stemming of the keyword mode, the HNSW rebuild and the statistics, and that the event is published after the commit. In Docker Compose the service runs from `Dockerfile`, which contains PyTorch for the CPU and the model.
