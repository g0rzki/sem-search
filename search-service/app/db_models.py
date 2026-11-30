from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Computed, DateTime, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.embeddings import EMBEDDING_DIMENSIONS

# Default HNSW settings of pgvector.
HNSW_M = 16
HNSW_EF_CONSTRUCTION = 64


class IndexEntryRow(Base):
    __tablename__ = "index_entries"

    # Id of the document in document-service; this service does not assign ids.
    document_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSON)
    indexed_at: Mapped[datetime] = mapped_column(DateTime)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    # Kept up to date by PostgreSQL from the title and content (English stemming).
    search_text = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', title || ' ' || content)", persisted=True)
    )

    __table_args__ = (
        Index(
            "ix_index_entries_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": HNSW_M, "ef_construction": HNSW_EF_CONSTRUCTION},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_index_entries_search_text_gin", "search_text", postgresql_using="gin"),
    )
