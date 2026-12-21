import time
from datetime import UTC, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import bindparam, delete, func, select, text

from app.db_models import HNSW_EF_CONSTRUCTION, HNSW_M, IndexEntryRow
from app.embeddings import EMBEDDING_DIMENSIONS
from app.models import HnswBuild, HnswSettings, IndexEntry, IndexStats, SearchHit, SearchMode

HNSW_INDEX = "ix_index_entries_embedding_hnsw"
# Default hnsw.ef_search of pgvector.
DEFAULT_EF_SEARCH = 40
GIN_INDEX = "ix_index_entries_search_text_gin"

# Nearest neighbours by cosine distance; the score is the cosine similarity. Both vector modes
# run this query and differ only in the settings applied before it.
VECTOR_SQL = """
    SELECT document_id, title, 1 - (embedding <=> :vector) AS score
    FROM index_entries
    ORDER BY embedding <=> :vector
    LIMIT :k
"""

# Keyword baseline: PostgreSQL full-text search. A document must contain at least one word of
# the query (the words of plainto_tsquery joined with OR); ts_rank_cd ranks documents with more
# and closer matches higher.
KEYWORD_SQL = """
    WITH query AS (
        SELECT replace(plainto_tsquery('english', :query)::text, ' & ', ' | ')::tsquery AS terms
    )
    SELECT document_id, title, ts_rank_cd(search_text, terms) AS score
    FROM index_entries, query
    WHERE search_text @@ terms
    ORDER BY score DESC, document_id
    LIMIT :k
"""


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


def statement(mode: SearchMode, explain: bool = False):
    sql = KEYWORD_SQL if mode == SearchMode.KEYWORD else VECTOR_SQL
    query = text(("EXPLAIN " if explain else "") + sql)
    if mode != SearchMode.KEYWORD:
        query = query.bindparams(bindparam("vector", type_=Vector(EMBEDDING_DIMENSIONS)))
    return query


def search_params(mode: SearchMode, k: int, query: str, vector) -> dict:
    if mode == SearchMode.KEYWORD:
        return {"k": k, "query": query}
    return {"k": k, "vector": vector}


def apply_settings(db, mode: SearchMode, ef_search: int | None, k: int = 1) -> None:
    """Settings for the current transaction only (set_config with is_local = true)."""
    if mode == SearchMode.HNSW:
        # Make the planner use the HNSW index also for small tables.
        db.execute(text("SELECT set_config('enable_seqscan', 'off', true)"))
        # Size of the candidate list: larger finds more true neighbours, but slower. An HNSW
        # scan returns at most ef_search rows, so without a value the list holds k rows too.
        value = ef_search if ef_search is not None else max(k, DEFAULT_EF_SEARCH)
        db.execute(
            text("SELECT set_config('hnsw.ef_search', :value, true)"), {"value": str(value)}
        )
    elif mode == SearchMode.EXACT:
        # Without index scans PostgreSQL compares the query with every row.
        db.execute(text("SELECT set_config('enable_indexscan', 'off', true)"))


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
        return self.upsert_entries([document], [embedding])[0]

    def upsert_entries(
        self, documents: list[dict], embeddings: list[list[float]]
    ) -> list[IndexEntry]:
        """The same for many documents, in one transaction."""
        ids = [document["id"] for document in documents]
        now = datetime.now(UTC).replace(tzinfo=None)
        with self.sessions.begin() as db:
            existing = {
                row.document_id: row
                for row in db.scalars(
                    select(IndexEntryRow).where(IndexEntryRow.document_id.in_(ids))
                )
            }
            rows = []
            for document, embedding in zip(documents, embeddings, strict=True):
                row = existing.get(document["id"])
                if row is None:
                    row = IndexEntryRow(document_id=document["id"])
                    db.add(row)
                row.title = document["title"]
                row.content = document["content"]
                row.tags = list(document.get("tags", []))
                row.embedding = embedding
                row.indexed_at = now
                rows.append(row)
            db.flush()
            entries = [to_entry(row) for row in rows]
        return entries

    def remove_entry(self, document_id: int) -> bool:
        """Removes the document from the index. Returns True if it was there."""
        return self.remove_entries([document_id]) == 1

    def remove_entries(self, document_ids) -> int:
        """Removes the documents from the index and returns how many were there."""
        if not document_ids:
            return 0
        with self.sessions.begin() as db:
            result = db.execute(
                delete(IndexEntryRow).where(IndexEntryRow.document_id.in_(list(document_ids)))
            )
            return result.rowcount

    def indexed_ids(self) -> set[int]:
        with self.sessions() as db:
            return set(db.scalars(select(IndexEntryRow.document_id)))

    def count(self) -> int:
        with self.sessions() as db:
            return db.scalar(select(func.count()).select_from(IndexEntryRow))

    def rebuild_hnsw(self, settings: HnswSettings) -> HnswBuild:
        """Drops the HNSW index, compacts the table and builds the index again."""
        with self.sessions() as db:
            # VACUUM cannot run inside a transaction.
            connection = db.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
            connection.execute(text(f"DROP INDEX IF EXISTS {HNSW_INDEX}"))
            # Rewrites the table without rows removed earlier, so a smaller collection is
            # measured on a smaller table (rebuilds the GIN index too).
            connection.execute(text("VACUUM FULL ANALYZE index_entries"))
            started = time.perf_counter()
            # Validated integers; DDL does not accept bind parameters.
            connection.execute(text(
                f"CREATE INDEX {HNSW_INDEX} ON index_entries USING hnsw "
                f"(embedding vector_cosine_ops) WITH (m = {settings.m}, "
                f"ef_construction = {settings.ef_construction})"
            ))
            build_ms = (time.perf_counter() - started) * 1000
        stats = self.stats()
        return HnswBuild(
            m=settings.m,
            ef_construction=settings.ef_construction,
            build_ms=round(build_ms, 1),
            entries=stats.entries,
            index_bytes=stats.hnsw_bytes,
        )

    def stats(self) -> IndexStats:
        with self.sessions() as db:
            options = db.execute(
                text("SELECT reloptions FROM pg_class WHERE relname = :name"),
                {"name": HNSW_INDEX},
            ).scalar()
            sizes = db.execute(text(
                "SELECT pg_table_size('index_entries'), "
                f"pg_relation_size('{HNSW_INDEX}'), pg_relation_size('{GIN_INDEX}')"
            )).one()
        values = dict(option.split("=") for option in options or [])
        return IndexStats(
            entries=self.count(),
            hnsw=HnswSettings(
                m=int(values.get("m", HNSW_M)),
                ef_construction=int(values.get("ef_construction", HNSW_EF_CONSTRUCTION)),
            ),
            table_bytes=sizes[0],
            hnsw_bytes=sizes[1],
            gin_bytes=sizes[2],
        )

    def search(
        self,
        mode: SearchMode,
        k: int,
        query: str,
        vector: list[float] | None = None,
        ef_search: int | None = None,
    ) -> tuple[list[SearchHit], float]:
        """Returns the top-k hits and the milliseconds spent in the database."""
        with self.sessions.begin() as db:
            started = time.perf_counter()
            apply_settings(db, mode, ef_search, k)
            rows = db.execute(statement(mode), search_params(mode, k, query, vector)).all()
            database_ms = (time.perf_counter() - started) * 1000
        hits = [
            SearchHit(document_id=row.document_id, title=row.title, score=round(row.score, 4))
            for row in rows
        ]
        return hits, database_ms

    def query_plan(
        self, mode: SearchMode, k: int, query: str, vector=None, ef_search=None
    ) -> str:
        """EXPLAIN of the search query with the settings of the mode."""
        with self.sessions.begin() as db:
            apply_settings(db, mode, ef_search, k)
            plan = db.execute(statement(mode, explain=True), search_params(mode, k, query, vector))
            return "\n".join(plan.scalars())
