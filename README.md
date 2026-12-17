# Semantic Search with a Vector Database

Piotr Gorzkiewicz, 131438. Selected Topics in Contemporary Computer Science, area 3.4 Modern Data Systems, sample project no. 4.

A small web application that searches about 20,000 computer-science abstracts from arXiv by meaning, with an approximate HNSW index, with an exact nearest-neighbour scan and with PostgreSQL full-text search, and a benchmark that measures accuracy and latency of the three modes. The final documentation (`stage3_semantic_search_pg131438.pdf`) describes the design, the experiments and the results; this file explains how to build, run and test the project.

## Repository layout

| Path | Content |
|---|---|
| [`document-service/`](document-service/README.md) | Document Service (FastAPI, port 8101): documents, validation, lifecycle draft, published, archived; database `documents` |
| [`search-service/`](search-service/README.md) | Search Service (FastAPI, port 8102): embeddings (all-MiniLM-L6-v2), index in PostgreSQL with pgvector (HNSW) and full-text search (GIN), modes `hnsw`, `exact`, `keyword`, synchronisation and index administration; database `search` |
| `gateway/` | API gateway (Spring Cloud Gateway, port 8080), single address for clients; serves the web page `src/main/resources/static/index.html` |
| `eureka-server/` | service registry (Netflix Eureka, port 8761) |
| `scripts/` | `import_arxiv.py`: sampling, loading and indexing of the arXiv abstracts |
| `data/sample-1k.jsonl` | 1,000 abstracts of the sample for a quick start without the Kaggle download |
| `benchmark/` | `run_benchmark.py` (experiments), `plot_results.py` (tables and charts), `queries.json`, `judgments.csv`, `results/` (CSV files and charts of the final run) |
| `tests/integration/` | tests that send requests through the running gateway |
| `compose.yaml`, `postgres/init.sql` | the whole system in Docker Compose; PostgreSQL 17 with pgvector and one database per service |

The supporting infrastructure (gateway, registry, Redis cache for document reads, RabbitMQ events) is outside the evaluated scope, as allowed in Stage 1. Each service has its own README with its API, data and configuration.

## Requirements

- Docker with Compose v2 (on macOS for example colima; the system was run with `colima start --cpu 4 --memory 6`).
- Python 3.12 for the import script, the benchmark and the tests.
- Optional, to run the services outside Docker: JDK 21 and Maven 3.9 for the gateway and the registry.

## Running the whole system

```bash
docker compose up --build -d
docker compose ps
```

The first build takes several minutes, because the Search Service image downloads PyTorch (CPU) and the embedding model. When all containers are running (and healthy where they have a health check):

- web page: http://127.0.0.1:8080/ (search in three modes, side-by-side comparison, timings; second tab with documents, synchronisation and event processing),
- search API: `curl "http://127.0.0.1:8080/api/search?q=making+neural+networks+smaller&mode=hnsw&k=5"`,
- registry panel: http://127.0.0.1:8761/, RabbitMQ panel: http://127.0.0.1:15672/ (`guest` / `guest`).

`docker compose down` stops the system and keeps the data; `docker compose down -v` also deletes the volumes with all data.

## Loading the data

The scripts run from the repository root in one virtual environment:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r scripts/requirements.txt -r benchmark/requirements.txt
```

### Quick start: 1,000 abstracts included

`data/sample-1k.jsonl` holds the first 1,000 documents of the sample (a random subset; arXiv metadata is released under CC0). With the system running, two steps (about a minute) make all three search modes work on the web page and in the API:

```bash
.venv/bin/python scripts/import_arxiv.py load --input data/sample-1k.jsonl
.venv/bin/python scripts/import_arxiv.py index
```

### Full sample of 20,000 abstracts

Needed for the experiments. The data set is the arXiv metadata snapshot published by Cornell University on Kaggle: https://www.kaggle.com/datasets/Cornell-University/arxiv (a free Kaggle account is needed). Download the archive and unpack `arxiv-metadata-oai-snapshot.json` (about 5 GB). The file is not part of this archive.

```bash
.venv/bin/python scripts/import_arxiv.py sample --source ~/Downloads/arxiv-metadata-oai-snapshot.json
.venv/bin/python scripts/import_arxiv.py load
.venv/bin/python scripts/import_arxiv.py index
```

- `sample` keeps papers with a cs.* category, normalises whitespace, drops abstracts shorter than 50 characters and texts longer than the limits of the Document Service, removes duplicate titles and abstracts and draws 20,000 papers with seed 42 into `data/sample.jsonl` (ordered by a hash of seed and id, so every prefix is a random sample).
- `load` creates and publishes the documents through the gateway (a title that already exists is skipped, so the step can be repeated).
- `index` calls `POST /api/index/sync` until all published documents are in the index, then lets the Document Service consume the indexing events.

On an Apple M4 laptop `load` and `index` took about 5 minutes together.

## Running the experiments

```bash
.venv/bin/python benchmark/run_benchmark.py recall     # HNSW m 8/16/32, ef_search 10..160, recall@10 against exact
.venv/bin/python benchmark/run_benchmark.py scale      # 20k, 10k, 5k, 1k documents, three modes, index build time and size
.venv/bin/python scripts/import_arxiv.py index         # events of the documents indexed again by "scale"
.venv/bin/python benchmark/run_benchmark.py overhead   # through the gateway and directly (needs port 8102, see below)
.venv/bin/python benchmark/run_benchmark.py pool       # pooled top-10 of the 20 queries into benchmark/judgments.csv
.venv/bin/python benchmark/run_benchmark.py precision  # precision@10 from the judgments
.venv/bin/python benchmark/plot_results.py             # *_summary.csv tables and PNG charts in benchmark/results/
```

Each query is sent once to warm up and then three times; a result row holds the medians, and the summaries give the median and the 95th percentile over the queries. `recall` and `scale` rebuild the HNSW index through the API and restore the default index (m = 16, ef_construction = 64) at the end.

The results in `benchmark/results/` come from a run with the services on the host and PostgreSQL in Docker, as planned in Stage 2. In Docker Compose the services are not published on the host, so the direct path of `overhead` needs the services started on the host (see "Running the services on the host").

The relevance labels in `benchmark/judgments.csv` (375 query-document pairs) were assigned by an AI assistant (Claude, Anthropic) with one written criterion, without information about the search mode; see section 8.3 of the documentation. The file can be checked or changed and `precision` recomputes the results.

## Running the services on the host

```bash
docker compose up -d postgres
docker run --name semsearch-redis -p 127.0.0.1:6379:6379 -d redis:7-alpine
docker run --name semsearch-rabbitmq -p 127.0.0.1:5672:5672 -p 127.0.0.1:15672:15672 -d rabbitmq:3.13-management-alpine
docker build -t semsearch-eureka eureka-server
docker run --name semsearch-eureka -p 127.0.0.1:8761:8761 -d semsearch-eureka

# each in its own terminal; the .venv of a service: python3.12 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
(cd document-service && .venv/bin/python -m uvicorn app.main:app --port 8101)
(cd search-service && .venv/bin/python -m uvicorn app.main:app --port 8102)
(cd gateway && mvn spring-boot:run)
```

All settings have defaults for this setup (environment variables `DATABASE_URL`, `REDIS_URL`, `RABBITMQ_URL`, `EUREKA_SERVER_URL`, `EMBEDDING_MODEL`); `compose.yaml` shows the values used in containers.

## Tests

```bash
(cd document-service && .venv/bin/python -m pytest -q)        # 32 passed, 2 skipped
(cd search-service && .venv/bin/python -m pytest -q)          # 38 passed, 13 skipped
(cd scripts && ../.venv/bin/python -m pytest -q)              # 7 passed
(cd benchmark && ../.venv/bin/python -m pytest -q)            # 14 passed
```

Unit tests need no containers: the embedding model, the registry client and the broker are replaced by test doubles. The skipped tests check the SQL on PostgreSQL with pgvector (HNSW and GIN plans, ranking, index rebuild); they run with the test databases of the Compose PostgreSQL:

```bash
(cd document-service && TEST_DATABASE_URL=postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/documents_test .venv/bin/python -m pytest -q)   # 34 passed
(cd search-service && TEST_DATABASE_URL=postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/search_test .venv/bin/python -m pytest -q)       # 51 passed
```

Integration tests run against the running system (in Compose or on the host):

```bash
.venv/bin/python -m pip install -r tests/integration/requirements.txt
.venv/bin/python -m pytest tests/integration -q                # 7 passed
```

## Main results (20,001 documents, Apple M4)

| Measurement | Result (times in ms) |
|---|---|
| exact scan, database time | median 42.1, p95 49.2 |
| HNSW m = 16, ef_search = 40 | recall@10 0.980, database median 2.6, p95 3.4 |
| HNSW m = 32, ef_search = 160 | recall@10 0.999, database median 4.1 |
| 1k to 20k documents, database median | hnsw 2.0 to 2.3, exact 3.8 to 41.3, keyword 6.3 to 110.1 |
| precision@10, 20 queries | hnsw 0.66, exact 0.65, keyword 0.28 |
| HTTP overhead, median | direct 0.6, through the gateway 1.1 |

## Use of AI

Claude (Anthropic) helped with the design, code, tests and documentation and assigned the relevance labels described above. The author ran and checked the system, the tests and the measurements on his own machine.
