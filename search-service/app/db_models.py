from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class IndexEntryRow(Base):
    __tablename__ = "index_entries"

    # Id of the document in document-service; this service does not assign ids.
    document_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSON)
    indexed_at: Mapped[datetime] = mapped_column(DateTime)
