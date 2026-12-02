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
from app.models import IndexEntry, SearchMode, SearchResponse, SearchTimings
from app.repository import IndexRepository, NotFoundError

SERVICE_NAME = "search-service"
DEFAULT_DATABASE_URL = "postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/search"
# Logical name of the document service in Eureka.
DOCUMENT_SERVICE = "DOCUMENT-SERVICE"
INDEXED_ROUTING_KEY = "document.indexed"


def document_indexed_event(entry: IndexEntry) -> dict:
    return {
        "event_id": f"evt-{uuid.uuid4().hex[:12]}",
        "event_type": "DocumentIndexed",
        "document_id": entry.document_id,
        "indexed_at": entry.indexed_at.isoformat(),
        "occurred_at": datetime.now(UTC).isoformat(),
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

    app = FastAPI(
        title="Search Service",
        description="SemSearch: keeps an index of published documents and answers search queries",
        version="0.5.0",
        lifespan=lifespan,
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/index/documents/{document_id}", response_model=IndexEntry)
    def get_index_entry(document_id: int) -> IndexEntry:
        try:
            return app.state.repository.get_entry(document_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/search", response_model=SearchResponse)
    async def search(
        q: Annotated[str, Query(min_length=1, max_length=200)],
        mode: SearchMode = SearchMode.HNSW,
        k: Annotated[int, Query(ge=1, le=50)] = 10,
        ef_search: Annotated[int | None, Query(ge=1, le=1000)] = None,
    ) -> SearchResponse:
        if ef_search is not None and mode != SearchMode.HNSW:
            raise HTTPException(status_code=422, detail="ef_search applies only to mode hnsw")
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

    async def fetch_document(document_id: int) -> dict:
        # The address of document-service comes from the local copy of the Eureka registry.
        try:
            return await app.state.eureka_client.do_service(
                DOCUMENT_SERVICE,
                f"/documents/{document_id}",
                return_type="json",
                timeout=3,
            )
        except HTTPError as exc:  # must come before URLError, its base class
            if exc.code == 404:
                raise HTTPException(
                    status_code=404, detail=f"Document {document_id} does not exist"
                ) from exc
            raise HTTPException(
                status_code=502, detail="Document service returned an HTTP error"
            ) from exc
        except (URLError, TimeoutError) as exc:
            raise HTTPException(
                status_code=503, detail="Document service is unavailable"
            ) from exc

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
        event = document_indexed_event(entry)
        try:
            await run_in_threadpool(app.state.event_broker.publish, INDEXED_ROUTING_KEY, event)
        except BrokerUnavailableError as exc:
            # The entry stays saved; indexing the document again sends a new event.
            raise HTTPException(status_code=503, detail="Message broker is unavailable") from exc
        return entry

    return app


app = create_app()
