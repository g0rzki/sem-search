# Document Service

The Document Service owns the text collection. It stores documents, validates them and manages their lifecycle; only published documents are made available for search. The Search Service reads published documents through this API and reports back with an event when a document has been indexed. The whole system and its configuration are described in the [main README](../README.md).

## Data and rules

A document has an identifier assigned by the service, a title (unique ignoring letter case, 1 to 200 characters), the content (1 to 5,000 characters), a list of tags (at most 10, each up to 50 characters, here the arXiv categories), a status and the time when it was indexed (`indexed_at`, empty until the Search Service reports it). Leading and trailing spaces are removed before validation.

The lifecycle rule: a new document is a `draft`; allowed changes are `draft -> published`, `published -> archived` and `draft -> archived`; an archived document cannot be published again. Setting the current status again is accepted and changes nothing.

Data is stored in PostgreSQL, database `documents`: tables `documents`, `document_index_status` (`indexed_at`) and `processed_events` (identifiers of consumed events). A status change locks the row (`SELECT ... FOR UPDATE`), so two concurrent changes of the same document are applied one after the other. Single-document reads are cached in Redis (cache-aside, key `semsearch:document-service:document:{id}`, 60 s); a write deletes the key after the commit, and when Redis is unavailable the service reads from the database.

## API

| Method | Path | Meaning | Success | Errors |
|---|---|---|---|---|
| GET | `/health` | status and name of the service | 200 | none |
| GET | `/ready` | database and cache state: `ok`, `degraded` (cache down) or `error` (database down) | 200 | 503 |
| GET | `/documents` | list ordered by id; `status` filter, `limit` 1 to 500 (default 100), `offset` | 200 | 422 |
| GET | `/documents/{id}` | one document; header `X-Cache: MISS`, `HIT` or `BYPASS` | 200 | 404, 422 |
| POST | `/documents` | creates a draft from `{"title", "content", "tags"}` | 201 | 409 (title exists), 422 |
| PATCH | `/documents/{id}/status` | changes the status: `{"status": "published"}` | 200 | 404, 409 (change not allowed), 422 |
| POST | `/documents/events/consume` | consumes up to `limit` (1 to 1000, default 50) `DocumentIndexed` events from RabbitMQ and records `indexed_at` | 200 | 422 (invalid event, returned to the queue), 503 (broker down) |

`422` means invalid input (FastAPI validation, `detail` is a list); `404`, `409` and `503` have a text `detail`. Interactive documentation: http://127.0.0.1:8101/docs when the service runs on the host.

The consumer acknowledges a message only after its own commit, stores the event id so that a repeated event changes nothing, does not move `indexed_at` back for an older event and returns `consumed_messages`, `unique_events_processed` and `documents_updated`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/documents` | database of the service |
| `REDIS_URL` | `redis://localhost:6379/0` | cache |
| `CACHE_PREFIX`, `CACHE_TTL_SECONDS` | `semsearch:document-service`, `60` | key prefix and lifetime of cached documents |
| `RABBITMQ_URL` | `amqp://guest:guest@127.0.0.1:5672/%2F` | broker of the indexing events |
| `EUREKA_SERVER_URL`, `SERVICE_NAME`, `SERVICE_PORT`, `INSTANCE_IP`, `INSTANCE_HOST` | `http://127.0.0.1:8761`, `DOCUMENT-SERVICE`, `8101`, `127.0.0.1`, `localhost` | registration in the service registry |

On an empty database the service creates its tables and three example documents (one of them published).

## Running and tests

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --port 8101
.venv/bin/python -m pytest -q          # 32 passed, 2 skipped
TEST_DATABASE_URL=postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/documents_test .venv/bin/python -m pytest -q   # 34 passed
```

The tests run without containers: by default each test gets its own SQLite file, and Redis, the registry client and the broker are replaced by test doubles. With `TEST_DATABASE_URL` the same tests and the PostgreSQL-specific ones (row locking, titles that change length when lower-cased) run on PostgreSQL. In Docker Compose the service runs from `Dockerfile` (Python 3.12 slim, Uvicorn on `0.0.0.0:8101`).
