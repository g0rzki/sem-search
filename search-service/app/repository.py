from datetime import UTC, datetime

from app.db_models import IndexEntryRow
from app.models import IndexEntry


class NotFoundError(Exception):
    """The document is not in the index."""


def to_entry(row: IndexEntryRow) -> IndexEntry:
    return IndexEntry(
        document_id=row.document_id,
        title=row.title,
        content=row.content,
        tags=list(row.tags),
        # SQLite keeps no time zone; times are stored in UTC.
        indexed_at=row.indexed_at.replace(tzinfo=UTC),
    )


class IndexRepository:
    """Index entries of this service. Every method uses its own session."""

    def __init__(self, sessions) -> None:
        self.sessions = sessions

    def get_entry(self, document_id: int) -> IndexEntry:
        with self.sessions() as db:
            row = db.get(IndexEntryRow, document_id)
            if row is None:
                raise NotFoundError(f"Document {document_id} is not indexed")
            return to_entry(row)

    def upsert_entry(self, document: dict) -> IndexEntry:
        """Adds the document to the index or refreshes its copy. Reads only the fields it needs."""
        with self.sessions.begin() as db:
            row = db.get(IndexEntryRow, document["id"])
            if row is None:
                row = IndexEntryRow(document_id=document["id"])
                db.add(row)
            row.title = document["title"]
            row.content = document["content"]
            row.tags = list(document.get("tags", []))
            row.indexed_at = datetime.now(UTC).replace(tzinfo=None)
            db.flush()
            entry = to_entry(row)
        return entry
