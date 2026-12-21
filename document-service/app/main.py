import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Response

from app import db_models  # noqa: F401  (registers the tables in Base.metadata)
from app.cache import JsonCache, make_redis
from app.database import Base, make_database
from app.discovery import make_eureka_client
from app.messaging import BrokerUnavailableError, InvalidEventError, RabbitEventBroker
from app.models import Document, DocumentCreate, DocumentStatus, DocumentStatusUpdate
from app.repository import ConflictError, DocumentRepository, EventResult, NotFoundError

SERVICE_NAME = "document-service"
DEFAULT_DATABASE_URL = "postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/documents"
INDEX_EVENTS_QUEUE = "document-service.index-events"
INDEXED_ROUTING_KEY = "document.indexed"

logger = logging.getLogger(__name__)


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
    database_url: str | None = None, redis_client=None, eureka_client=None, event_broker=None
) -> FastAPI:
    registry = eureka_client if eureka_client is not None else make_eureka_client(
        "DOCUMENT-SERVICE", 8101
    )
    broker = event_broker if event_broker is not None else RabbitEventBroker()

    @asynccontextmanager
    async def storage_lifespan(app: FastAPI):
        engine, sessions = make_database(
            database_url or os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
        )
        client = None
        try:
            client = redis_client if redis_client is not None else make_redis(
                os.getenv("REDIS_URL", "redis://localhost:6379/0")
            )
            Base.metadata.create_all(engine)
            app.state.repository = DocumentRepository(sessions)
            app.state.repository.seed_if_empty()
            app.state.redis = client
            app.state.cache = JsonCache(
                client,
                prefix=os.getenv("CACHE_PREFIX", "semsearch:document-service"),
                ttl=int(os.getenv("CACHE_TTL_SECONDS", "60")),
                resource_name="document",
            )
            yield
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                engine.dispose()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Database and cache first, then registration; shutdown in reverse order.
        async with storage_lifespan(app):
            app.state.event_broker = broker
            try:
                # The queue keeps events also while this service is stopped.
                broker.bind_queue(INDEX_EVENTS_QUEUE, INDEXED_ROUTING_KEY)
            except BrokerUnavailableError:
                logger.warning("Broker unavailable at startup; the queue is declared on consume")
            app.state.eureka_client = registry
            try:
                await registry.start()
                yield
            finally:
                await registry.stop()
                broker.close()

    docs = docs_settings()
    # Behind the gateway the docs leave out /health and /ready, which it does not expose.
    app = FastAPI(
        title="Document Service",
        description="SemSearch: stores documents and manages their publication lifecycle",
        version="1.0.0",
        lifespan=lifespan,
        **docs,
    )

    @app.get("/health", include_in_schema=not docs)
    def health() -> dict[str, str]:
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/ready", include_in_schema=not docs)
    def ready(response: Response) -> dict[str, str]:
        # The database is required, the cache is optional.
        database = "ok" if app.state.repository.is_available() else "down"
        cache = "ok" if app.state.cache.is_available() else "down"
        if database == "down":
            response.status_code = 503
            status = "error"
        else:
            status = "ok" if cache == "ok" else "degraded"
        return {"service": SERVICE_NAME, "status": status, "database": database, "cache": cache}

    @app.get("/documents", response_model=list[Document])
    def list_documents(
        status: DocumentStatus | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[Document]:
        return app.state.repository.list_documents(status, limit, offset)

    @app.get("/documents/{document_id}", response_model=Document)
    def get_document(document_id: int, response: Response) -> dict:
        # Cache-aside: try the cache first, read the database on MISS or BYPASS.
        cached, source = app.state.cache.get(document_id)
        if cached is not None:
            response.headers["X-Cache"] = source
            return cached
        try:
            document = app.state.repository.get_document(document_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        payload = document.model_dump(mode="json")
        if source != "BYPASS" and not app.state.cache.put(document_id, payload):
            source = "BYPASS"
        response.headers["X-Cache"] = source
        return payload

    @app.post("/documents", response_model=Document, status_code=201)
    def create_document(payload: DocumentCreate) -> Document:
        try:
            return app.state.repository.create_document(payload)
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.patch("/documents/{document_id}/status", response_model=Document)
    def change_document_status(document_id: int, payload: DocumentStatusUpdate) -> Document:
        try:
            document = app.state.repository.change_status(document_id, payload.status)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # Invalidate only after the change is committed in the database.
        app.state.cache.delete(document_id)
        return document

    def handle_document_indexed(event: dict) -> EventResult:
        # Reads only the fields it needs and ignores the rest of the event.
        event_id = str(event.get("event_id") or "")
        document_id = event.get("document_id")
        if not event_id or not isinstance(document_id, int):
            raise ValueError("Event needs event_id and document_id")
        indexed_at = datetime.fromisoformat(str(event.get("indexed_at")))
        result = app.state.repository.apply_index_event(event_id, document_id, indexed_at)
        if result == EventResult.UPDATED:
            # The change is committed, so the next read takes it from the database.
            app.state.cache.delete(document_id)
        return result

    @app.post("/documents/events/consume")
    def consume_events(limit: Annotated[int, Query(ge=1, le=1000)] = 50) -> dict[str, int]:
        results = []
        try:
            # Declared again in case the broker was down when the service started.
            app.state.event_broker.bind_queue(INDEX_EVENTS_QUEUE, INDEXED_ROUTING_KEY)
            consumed = app.state.event_broker.consume_available(
                INDEX_EVENTS_QUEUE,
                lambda event: results.append(handle_document_indexed(event)),
                limit,
            )
        except BrokerUnavailableError as exc:
            raise HTTPException(status_code=503, detail="Message broker is unavailable") from exc
        except InvalidEventError as exc:
            raise HTTPException(
                status_code=422, detail=f"Invalid event returned to the queue: {exc}"
            ) from exc
        return {
            "consumed_messages": consumed,
            "unique_events_processed": sum(r != EventResult.DUPLICATE for r in results),
            "documents_updated": sum(r == EventResult.UPDATED for r in results),
        }

    return app


app = create_app()
