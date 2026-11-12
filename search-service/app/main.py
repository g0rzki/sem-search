import os
from contextlib import asynccontextmanager
from typing import Annotated
from urllib.error import HTTPError, URLError

from fastapi import FastAPI, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from app import db_models  # noqa: F401  (registers the tables in Base.metadata)
from app.database import Base, make_database
from app.discovery import make_eureka_client
from app.models import IndexEntry, SearchMode, SearchResponse
from app.repository import IndexRepository, NotFoundError

SERVICE_NAME = "search-service"
# Logical name of the document service in Eureka.
DOCUMENT_SERVICE = "DOCUMENT-SERVICE"


def create_app(database_url: str | None = None, eureka_client=None) -> FastAPI:
    registry = eureka_client if eureka_client is not None else make_eureka_client(
        "SEARCH-SERVICE", 8102
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine, sessions = make_database(
            database_url or os.getenv("DATABASE_URL", "sqlite:///./search.db")
        )
        try:
            Base.metadata.create_all(engine)
            app.state.repository = IndexRepository(sessions)
            app.state.eureka_client = registry
            try:
                await registry.start()
                yield
            finally:
                await registry.stop()
        finally:
            engine.dispose()

    app = FastAPI(
        title="Search Service",
        description="SemSearch: keeps an index of published documents and answers search queries",
        version="0.1.0",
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
    def search(
        q: Annotated[str, Query(min_length=1, max_length=200)],
        mode: SearchMode = SearchMode.KEYWORD,
        k: Annotated[int, Query(ge=1, le=50)] = 10,
    ) -> SearchResponse:
        results = app.state.repository.search_keyword(q, k)
        return SearchResponse(query=q, mode=mode, k=k, results=results)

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
        # The repository uses blocking SQLAlchemy calls, so they run in a worker thread.
        return await run_in_threadpool(app.state.repository.upsert_entry, document)

    return app


app = create_app()
