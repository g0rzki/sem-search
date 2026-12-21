import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated
from urllib.error import HTTPError, URLError

from fastapi import FastAPI, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from app import db_models  # noqa: F401  (registers the tables in Base.metadata)
from app.database import make_database, prepare_schema
from app.discovery import make_eureka_client
from app.embeddings import DEFAULT_MODEL, SentenceEncoder, document_text
from app.messaging import BrokerUnavailableError, RabbitEventBroker
from app.models import (
    HnswBuild,
    HnswSettings,
    IndexEntry,
    IndexStats,
    SearchMode,
    SearchResponse,
    SearchTimings,
    SyncResult,
)
from app.repository import IndexRepository, NotFoundError

SERVICE_NAME = "search-service"
DEFAULT_DATABASE_URL = "postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/search"
# Logical name of the document service in Eureka.
DOCUMENT_SERVICE = "DOCUMENT-SERVICE"
# Largest page of GET /documents in document-service.
PAGE_SIZE = 500
INDEXED_ROUTING_KEY = "document.indexed"


def document_indexed_event(entry: IndexEntry) -> dict:
    return {
        "event_id": f"evt-{uuid.uuid4().hex[:12]}",
        "event_type": "DocumentIndexed",
        "document_id": entry.document_id,
        "indexed_at": entry.indexed_at.isoformat(),
        "occurred_at": datetime.now(UTC).isoformat(),
    }


def docs_settings() -> dict:
    """Swagger UI behind the gateway. With DOCS_PREFIX the docs move under that path, which
    the gateway forwards unchanged, and "Try it out" sends requests through its /api routes."""
    prefix = os.getenv("DOCS_PREFIX", "")
    if not prefix:
        return {}
    return {
        "docs_url": f"{prefix}/docs",
        "openapi_url": f"{prefix}/openapi.json",
        "redoc_url": None,
        "servers": [{"url": "/api"}],
    }


def create_app(
    database_url: str | None = None,
    eureka_client=None,
    event_broker=None,
    encoder=None,
    repository=None,
) -> FastAPI:
    """encoder and repository can be replaced in tests; by default the lifespan loads the
    embedding model and connects to PostgreSQL."""
    registry = eureka_client if eureka_client is not None else make_eureka_client(
        "SEARCH-SERVICE", 8102
    )
    broker = event_broker if event_broker is not None else RabbitEventBroker()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = None
        try:
            if repository is None:
                engine, sessions = make_database(
                    database_url or os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
                )
                prepare_schema(engine)
                app.state.repository = IndexRepository(sessions)
            else:
                app.state.repository = repository
            # Loading the model takes a few seconds; it happens once, before serving requests.
            app.state.encoder = (
                encoder
                if encoder is not None
                else SentenceEncoder(os.getenv("EMBEDDING_MODEL", DEFAULT_MODEL))
            )
            app.state.eureka_client = registry
            app.state.event_broker = broker
            try:
                await registry.start()
                yield
            finally:
                await registry.stop()
        finally:
            broker.close()
            if engine is not None:
                engine.dispose()

    docs = docs_settings()
    # Behind the gateway the docs leave out /health, which it does not expose.
    app = FastAPI(
        title="Search Service",
        description="SemSearch: keeps an index of published documents and answers search queries",
        version="1.0.0",
        lifespan=lifespan,
        **docs,
    )

    @app.get("/health", include_in_schema=not docs)
    def health() -> dict[str, str]:
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/index/documents/{document_id}", response_model=IndexEntry)
    def get_index_entry(document_id: int) -> IndexEntry:
        try:
            return app.state.repository.get_entry(document_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/index/stats", response_model=IndexStats)
    def index_stats() -> IndexStats:
        return app.state.repository.stats()

    @app.post("/index/hnsw", response_model=HnswBuild)
    def rebuild_hnsw(settings: HnswSettings) -> HnswBuild:
        """Builds the HNSW index again with other parameters (for the measurements)."""
        return app.state.repository.rebuild_hnsw(settings)

    @app.get("/search", response_model=SearchResponse)
    async def search(
        q: Annotated[str, Query(min_length=1, max_length=200)],
        mode: SearchMode = SearchMode.HNSW,
        k: Annotated[int, Query(ge=1, le=50)] = 10,
        ef_search: Annotated[int | None, Query(ge=1, le=1000)] = None,
    ) -> SearchResponse:
        if ef_search is not None and mode != SearchMode.HNSW:
            raise HTTPException(status_code=422, detail="ef_search applies only to mode hnsw")
        if ef_search is not None and ef_search < k:
            # An HNSW scan returns at most ef_search rows.
            raise HTTPException(status_code=422, detail="ef_search must be at least k")
        started = time.perf_counter()
        vector, embedding_ms = None, 0.0
        if mode != SearchMode.KEYWORD:
            [vector] = await run_in_threadpool(app.state.encoder.encode, [q])
            embedding_ms = (time.perf_counter() - started) * 1000
        results, database_ms = await run_in_threadpool(
            app.state.repository.search, mode, k, q, vector, ef_search
        )
        total_ms = (time.perf_counter() - started) * 1000
        timings = SearchTimings(
            embedding=round(embedding_ms, 3),
            database=round(database_ms, 3),
            total=round(total_ms, 3),
        )
        return SearchResponse(
            query=q, mode=mode, k=k, ef_search=ef_search, results=results, timings_ms=timings
        )

    async def call_document_service(path: str, not_found: str | None = None):
        # The address of document-service comes from the local copy of the Eureka registry.
        try:
            return await app.state.eureka_client.do_service(
                DOCUMENT_SERVICE, path, return_type="json", timeout=3
            )
        except HTTPError as exc:  # must come before URLError, its base class
            if exc.code == 404 and not_found is not None:
                raise HTTPException(status_code=404, detail=not_found) from exc
            raise HTTPException(
                status_code=502, detail="Document service returned an HTTP error"
            ) from exc
        except (URLError, TimeoutError) as exc:
            raise HTTPException(
                status_code=503, detail="Document service is unavailable"
            ) from exc

    async def fetch_document(document_id: int) -> dict:
        return await call_document_service(
            f"/documents/{document_id}", not_found=f"Document {document_id} does not exist"
        )

    async def fetch_published() -> list[dict]:
        """All published documents, read page by page."""
        documents, offset = [], 0
        while True:
            page = await call_document_service(
                f"/documents?status=published&limit={PAGE_SIZE}&offset={offset}"
            )
            documents.extend(page)
            if len(page) < PAGE_SIZE:
                return documents
            offset += PAGE_SIZE

    async def publish_indexed(entries: list[IndexEntry]) -> None:
        events = [document_indexed_event(entry) for entry in entries]
        try:
            await run_in_threadpool(
                app.state.event_broker.publish_many, INDEXED_ROUTING_KEY, events
            )
        except BrokerUnavailableError as exc:
            # The entries stay saved; indexing them again sends new events.
            raise HTTPException(status_code=503, detail="Message broker is unavailable") from exc

    @app.post("/index/documents/{document_id}", response_model=IndexEntry)
    async def index_document(document_id: int) -> IndexEntry:
        document = await fetch_document(document_id)
        if document.get("status") != "published":
            # Only published documents may be searchable, so an older copy is removed.
            await run_in_threadpool(app.state.repository.remove_entry, document_id)
            raise HTTPException(
                status_code=409, detail=f"Document {document_id} is not published"
            )

        # Blocking model, SQLAlchemy and pika calls run in a worker thread. The event is
        # published after the commit, so a rejected or failed write never produces an event.
        text = document_text(document["title"], document["content"])
        [embedding] = await run_in_threadpool(app.state.encoder.encode, [text])
        entry = await run_in_threadpool(app.state.repository.upsert_entry, document, embedding)
        await publish_indexed([entry])
        return entry

    @app.post("/index/sync", response_model=SyncResult)
    async def sync_index(
        batch: Annotated[int, Query(ge=1, le=2000)] = 500,
        max_documents: Annotated[int | None, Query(ge=1)] = None,
    ) -> SyncResult:
        """Makes the index match the published documents. Adds at most `batch` missing
        documents per call, so one call stays short; call again until `remaining` is 0.
        With `max_documents` the index keeps only the published documents with the lowest
        ids (a subset of the collection for the scaling measurements)."""
        published = sorted(await fetch_published(), key=lambda document: document["id"])
        target = published[:max_documents] if max_documents is not None else published
        target_ids = {document["id"] for document in target}
        repository = app.state.repository

        indexed_ids = await run_in_threadpool(repository.indexed_ids)
        removed = await run_in_threadpool(repository.remove_entries, indexed_ids - target_ids)
        missing = [document for document in target if document["id"] not in indexed_ids]
        added = missing[:batch]
        entries = []
        if added:
            texts = [document_text(d["title"], d["content"]) for d in added]
            embeddings = await run_in_threadpool(app.state.encoder.encode, texts)
            entries = await run_in_threadpool(repository.upsert_entries, added, embeddings)
            await publish_indexed(entries)
        return SyncResult(
            published=len(published),
            target=len(target),
            indexed=len(entries),
            removed=removed,
            remaining=len(missing) - len(entries),
            entries=await run_in_threadpool(repository.count),
        )

    return app


app = create_app()
