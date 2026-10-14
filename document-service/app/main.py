from fastapi import FastAPI

SERVICE_NAME = "document-service"


def create_app() -> FastAPI:
    app = FastAPI(
        title="Document Service",
        description="SemSearch: stores documents and manages their publication lifecycle",
        version="0.1.0",
    )
    # Each application instance gets its own in-memory store.
    app.state.documents = {}

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": SERVICE_NAME}

    return app


app = create_app()
