from app.models import Document, DocumentCreate, DocumentStatus
from app.rules import can_change_status


class NotFoundError(Exception):
    """The requested document does not exist."""


class ConflictError(Exception):
    """The operation conflicts with the current state of the store."""


SEED_DOCUMENTS = [
    {
        "title": "Dense retrieval with sentence embeddings",
        "content": "Sentence embedding models map short texts to dense vectors, so a document "
        "can be found by vector similarity even when it uses different words than the query.",
        "tags": ["cs.IR", "cs.CL"],
        "status": DocumentStatus.DRAFT,
    },
    {
        "title": "Approximate nearest neighbour search with HNSW graphs",
        "content": "Hierarchical navigable small world graphs find close vectors much faster "
        "than an exact scan, at the cost of sometimes missing a few true nearest neighbours.",
        "tags": ["cs.DS", "cs.IR"],
        "status": DocumentStatus.PUBLISHED,
    },
    {
        "title": "Ranking documents with inverted indexes",
        "content": "Keyword search maps terms to the documents that contain them and ranks the "
        "matches by term statistics, which works well when query and document share words.",
        "tags": ["cs.IR"],
        "status": DocumentStatus.ARCHIVED,
    },
]


class DocumentStore:
    """In-memory storage. The data lives only as long as the process."""

    def __init__(self) -> None:
        self._documents: dict[int, Document] = {}
        self._next_id = 1
        for fields in SEED_DOCUMENTS:
            self._insert(**fields)

    def list_documents(
        self, status: DocumentStatus | None = None, limit: int = 100, offset: int = 0
    ) -> list[Document]:
        # Documents are kept in id order, so pages are stable between requests.
        documents = [
            doc for doc in self._documents.values() if status is None or doc.status == status
        ]
        return documents[offset : offset + limit]

    def get_document(self, document_id: int) -> Document:
        try:
            return self._documents[document_id]
        except KeyError as exc:
            raise NotFoundError(f"Document {document_id} does not exist") from exc

    def create_document(self, data: DocumentCreate) -> Document:
        # Check everything before writing, so a rejected request changes nothing.
        if self._title_taken(data.title):
            raise ConflictError(f"Document with title '{data.title}' already exists")
        return self._insert(**data.model_dump(), status=DocumentStatus.DRAFT)

    def change_status(self, document_id: int, new_status: DocumentStatus) -> Document:
        document = self.get_document(document_id)
        if not can_change_status(document.status, new_status):
            raise ConflictError(
                f"Cannot change document status from '{document.status}' to '{new_status}'"
            )
        document.status = new_status
        return document

    def _title_taken(self, title: str) -> bool:
        key = title.casefold()
        return any(doc.title.casefold() == key for doc in self._documents.values())

    def _insert(self, **fields) -> Document:
        document = Document(id=self._next_id, **fields)
        self._documents[document.id] = document
        self._next_id += 1
        return document
