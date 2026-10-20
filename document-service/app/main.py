from typing import Annotated

from fastapi import FastAPI, HTTPException, Query

from app.models import Document, DocumentCreate, DocumentStatus, DocumentStatusUpdate
from app.store import ConflictError, DocumentStore, NotFoundError

SERVICE_NAME = "document-service"


def create_app() -> FastAPI:
    app = FastAPI(
        title="Document Service",
        description="SemSearch: stores documents and manages their publication lifecycle",
        version="0.1.0",
    )
    # Each application instance gets its own in-memory store.
    app.state.store = DocumentStore()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/documents", response_model=list[Document])
    def list_documents(
        status: DocumentStatus | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[Document]:
        return app.state.store.list_documents(status, limit, offset)

    @app.get("/documents/{document_id}", response_model=Document)
    def get_document(document_id: int) -> Document:
        try:
            return app.state.store.get_document(document_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/documents", response_model=Document, status_code=201)
    def create_document(payload: DocumentCreate) -> Document:
        try:
            return app.state.store.create_document(payload)
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.patch("/documents/{document_id}/status", response_model=Document)
    def change_document_status(document_id: int, payload: DocumentStatusUpdate) -> Document:
        try:
            return app.state.store.change_status(document_id, payload.status)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    return app


app = create_app()
