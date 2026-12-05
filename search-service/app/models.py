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


class SyncResult(BaseModel):
    """Outcome of one synchronisation call."""

    published: int  # published documents in document-service
    target: int  # documents the index should contain (all published or the first max_documents)
    indexed: int  # added in this call
    removed: int  # removed in this call: no longer published or outside max_documents
    remaining: int  # still missing after this call; call again until 0
    entries: int  # entries in the index after this call


class SearchMode(StrEnum):
    HNSW = "hnsw"  # approximate nearest neighbours with the HNSW index
    EXACT = "exact"  # exact nearest neighbours: the same query with index scans turned off
    KEYWORD = "keyword"  # PostgreSQL full-text search


class SearchHit(BaseModel):
    document_id: int
    title: str
    score: float


class SearchTimings(BaseModel):
    """Milliseconds spent inside the service."""

    embedding: float  # encoding the query (0 for keyword search)
    database: float  # the database query, including its settings
    total: float  # the whole request handler


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    k: int
    ef_search: int | None
    results: list[SearchHit]
    timings_ms: SearchTimings
