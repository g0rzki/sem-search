import re
from collections.abc import Callable
from datetime import UTC, datetime

from app.db_models import IndexEntryRow
from app.models import IndexEntry, SearchHit


def words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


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

    def upsert_entry(
        self, document: dict, before_commit: Callable[[IndexEntry], None] | None = None
    ) -> IndexEntry:
        """Adds the document to the index or refreshes its copy. Reads only the fields it needs.

        before_commit runs as the last step of the transaction; if it raises, nothing is saved.
        """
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
            if before_commit is not None:
                before_commit(entry)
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
        """Score = share of query words found in the title or content of a document."""
        query_words = words(query)
        if not query_words:
            return []
        with self.sessions() as db:
            rows = db.query(IndexEntryRow).all()
        hits = []
        for row in rows:
            found = len(query_words & words(f"{row.title} {row.content}"))
            if found:
                score = round(found / len(query_words), 3)
                hits.append(SearchHit(document_id=row.document_id, title=row.title, score=score))
        hits.sort(key=lambda hit: (-hit.score, hit.document_id))
        return hits[:k]
