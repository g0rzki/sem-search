from fastapi import FastAPI, HTTPException

from app.models import Document
from app.store import DocumentStore, NotFoundError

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
    def list_documents() -> list[Document]:
        return app.state.store.list_documents()

    @app.get("/documents/{document_id}", response_model=Document)
    def get_document(document_id: int) -> Document:
        try:
            return app.state.store.get_document(document_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return app


app = create_app()
