import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

from app import db_models  # noqa: F401  (registers the tables in Base.metadata)
from app.database import Base, make_database
from app.discovery import make_eureka_client
from app.models import IndexEntry
from app.repository import IndexRepository, NotFoundError

SERVICE_NAME = "search-service"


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

    return app


app = create_app()
