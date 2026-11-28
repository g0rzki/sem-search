from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class DocumentRow(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    # Case-folded title; the unique constraint keeps titles unique regardless of letter case.
    # Text, because case folding can make a title longer (e.g. the German sharp s becomes "ss").
    title_key: Mapped[str] = mapped_column(Text, unique=True)
    content: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20))
    index_status: Mapped["DocumentIndexRow | None"] = relationship(lazy="joined")


class DocumentIndexRow(Base):
    """When search-service last indexed the document. Kept in its own table, so an existing
    database gets it from create_all without changing the documents table."""

    __tablename__ = "document_index_status"

    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    indexed_at: Mapped[datetime] = mapped_column(DateTime)


class ProcessedEventRow(Base):
    """Ids of events already applied; a repeated delivery of the same event is skipped."""

    __tablename__ = "processed_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime)
