from datetime import UTC, datetime

from sqlalchemy import text

from app.db_models import IndexEntryRow
from app.models import IndexEntry, SearchHit

# Keyword baseline: PostgreSQL full-text search. A document must contain at least one word of
# the query (the words of plainto_tsquery joined with OR); ts_rank_cd ranks documents with more
# and closer matches higher.
KEYWORD_SQL = text(
    """
    WITH query AS (
        SELECT replace(plainto_tsquery('english', :query)::text, ' & ', ' | ')::tsquery AS terms
    )
    SELECT document_id, title, ts_rank_cd(search_text, terms) AS score
    FROM index_entries, query
    WHERE search_text @@ terms
    ORDER BY score DESC, document_id
    LIMIT :k
    """
)


class NotFoundError(Exception):
    """The document is not in the index."""


def to_entry(row: IndexEntryRow) -> IndexEntry:
    return IndexEntry(
        document_id=row.document_id,
        title=row.title,
        content=row.content,
        tags=list(row.tags),
        # Times are stored in UTC without a time zone.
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

    def upsert_entry(self, document: dict, embedding: list[float]) -> IndexEntry:
        """Adds the document to the index or refreshes its copy. Reads only the fields it needs."""
        with self.sessions.begin() as db:
            row = db.get(IndexEntryRow, document["id"])
            if row is None:
                row = IndexEntryRow(document_id=document["id"])
                db.add(row)
            row.title = document["title"]
            row.content = document["content"]
            row.tags = list(document.get("tags", []))
            row.embedding = embedding
            row.indexed_at = datetime.now(UTC).replace(tzinfo=None)
            db.flush()
            entry = to_entry(row)
        return entry

    def remove_entry(self, document_id: int) -> bool:
        """Removes the document from the index. Returns True if it was there."""
        with self.sessions.begin() as db:
            row = db.get(IndexEntryRow, document_id)
            if row is None:
                return False
            db.delete(row)
            return True

    def search_keyword(self, query: str, k: int) -> list[SearchHit]:
        with self.sessions() as db:
            rows = db.execute(KEYWORD_SQL, {"query": query, "k": k}).all()
        return [
            SearchHit(document_id=row.document_id, title=row.title, score=round(row.score, 4))
            for row in rows
        ]
