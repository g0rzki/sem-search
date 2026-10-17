from enum import StrEnum

from pydantic import BaseModel


class DocumentStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class Document(BaseModel):
    """A document as stored and returned by the service."""

    id: int
    title: str
    content: str
    tags: list[str]
    status: DocumentStatus
