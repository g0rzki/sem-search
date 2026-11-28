from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.db_models import DocumentIndexRow, DocumentRow, ProcessedEventRow
from app.models import Document, DocumentCreate, DocumentStatus
from app.rules import can_change_status


class NotFoundError(Exception):
    """The requested document does not exist."""


class ConflictError(Exception):
    """The operation conflicts with the current state of the data."""


class EventResult(StrEnum):
    """What applying one event changed."""

    DUPLICATE = "duplicate"  # event_id already processed, nothing to do
    UNCHANGED = "unchanged"  # new event, but the document needs no change
    UPDATED = "updated"  # new event that changed indexed_at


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
    # SQLite keeps no time zone; times are stored in UTC.
    indexed_at = row.index_status.indexed_at.replace(tzinfo=UTC) if row.index_status else None
    return Document(
        id=row.id,
        title=row.title,
        content=row.content,
        tags=row.tags,
        status=row.status,
        indexed_at=indexed_at,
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
        # FOR UPDATE locks the row in PostgreSQL, so two status changes cannot both pass
        # the rule against the same old status. "of" limits the lock to documents, because
        # PostgreSQL does not lock the outer-joined index status.
        with self.sessions.begin() as db:
            row = db.get(DocumentRow, document_id, with_for_update={"of": DocumentRow})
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

    def apply_index_event(
        self, event_id: str, document_id: int, indexed_at: datetime
    ) -> EventResult:
        """Saves the indexing time once per event_id, in one transaction with the event_id."""
        with self.sessions.begin() as db:
            if db.get(ProcessedEventRow, event_id) is not None:
                return EventResult.DUPLICATE
            now = datetime.now(UTC).replace(tzinfo=None)
            db.add(ProcessedEventRow(event_id=event_id, processed_at=now))
            if db.get(DocumentRow, document_id) is None:
                # Recorded as processed, so the message is not delivered again and again.
                return EventResult.UNCHANGED
            indexed_at = indexed_at.astimezone(UTC).replace(tzinfo=None)
            status = db.get(DocumentIndexRow, document_id, with_for_update=True)
            if status is None:
                db.add(DocumentIndexRow(document_id=document_id, indexed_at=indexed_at))
            elif indexed_at > status.indexed_at:
                status.indexed_at = indexed_at
            else:
                # An older event arrived late; it must not move indexed_at back.
                return EventResult.UNCHANGED
            return EventResult.UPDATED
