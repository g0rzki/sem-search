from datetime import datetime

from pydantic import BaseModel


class IndexEntry(BaseModel):
    """Copy of a published document kept by this service for searching."""

    document_id: int
    title: str
    content: str
    tags: list[str]
    indexed_at: datetime
