from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel


class IndexEntry(BaseModel):
    """Copy of a published document kept by this service for searching."""

    document_id: int
    title: str
    content: str
    tags: list[str]
    indexed_at: datetime


class SearchMode(StrEnum):
    KEYWORD = "keyword"


class SearchHit(BaseModel):
    document_id: int
    title: str
    score: float


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    k: int
    results: list[SearchHit]
