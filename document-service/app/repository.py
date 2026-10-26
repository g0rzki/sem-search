from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.db_models import DocumentRow
from app.models import Document, DocumentCreate, DocumentStatus
from app.rules import can_change_status


class NotFoundError(Exception):
    """The requested document does not exist."""


class ConflictError(Exception):
    """The operation conflicts with the current state of the data."""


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


def to_document(row: DocumentRow) -> Document:
    return Document(
        id=row.id, title=row.title, content=row.content, tags=row.tags, status=row.status
    )


class DocumentRepository:
    """Database access. Every operation uses its own session."""

    def __init__(self, sessions) -> None:
        self.sessions = sessions

    def is_available(self) -> bool:
        try:
            with self.sessions() as session:
                session.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError:
            return False

    def seed_if_empty(self) -> None:
        # Initial data goes only into an empty database, so a restart keeps all changes.
        with self.sessions.begin() as db:
            if db.scalar(select(DocumentRow.id).limit(1)) is None:
                for fields in SEED_DOCUMENTS:
                    db.add(DocumentRow(title_key=fields["title"].casefold(), **fields))

    def list_documents(
        self, status: DocumentStatus | None = None, limit: int = 100, offset: int = 0
    ) -> list[Document]:
        query = select(DocumentRow).order_by(DocumentRow.id)
        if status is not None:
            query = query.where(DocumentRow.status == status)
        with self.sessions() as db:
            rows = db.scalars(query.limit(limit).offset(offset))
            return [to_document(row) for row in rows]

    def get_document(self, document_id: int) -> Document:
        with self.sessions() as db:
            row = db.get(DocumentRow, document_id)
            if row is None:
                raise NotFoundError(f"Document {document_id} does not exist")
            return to_document(row)

    def create_document(self, data: DocumentCreate) -> Document:
        try:
            with self.sessions.begin() as db:
                row = DocumentRow(
                    title_key=data.title.casefold(),
                    status=DocumentStatus.DRAFT,
                    **data.model_dump(),
                )
                db.add(row)
                db.flush()
                document = to_document(row)
        except IntegrityError as exc:
            # The only unique constraint is the title, so this is a duplicate title.
            raise ConflictError(f"Document with title '{data.title}' already exists") from exc
        return document

    def change_status(self, document_id: int, new_status: DocumentStatus) -> Document:
        # Read, check the rule, change, commit. An exception rolls the transaction back.
        with self.sessions.begin() as db:
            row = db.get(DocumentRow, document_id)
            if row is None:
                raise NotFoundError(f"Document {document_id} does not exist")
            current = DocumentStatus(row.status)
            if not can_change_status(current, new_status):
                raise ConflictError(
                    f"Cannot change document status from '{current}' to '{new_status}'"
                )
            row.status = new_status
            document = to_document(row)
        return document
