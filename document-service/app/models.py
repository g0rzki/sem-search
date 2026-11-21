from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# Whitespace is stripped before the length is checked, so "   " is not a valid title.
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


class DocumentStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class DocumentCreate(BaseModel):
    """Body of POST /documents. The id and the status are set by the service."""

    model_config = ConfigDict(extra="forbid")

    title: Title
    content: Content
    tags: list[Tag] = Field(default_factory=list, max_length=10)


class DocumentStatusUpdate(BaseModel):
    """Body of PATCH /documents/{document_id}/status."""

    model_config = ConfigDict(extra="forbid")

    status: DocumentStatus


class Document(BaseModel):
    """A document as stored and returned by the service."""

    id: int
    title: str
    content: str
    tags: list[str]
    status: DocumentStatus
    # Set when search-service reports that the document was indexed.
    indexed_at: datetime | None = None
