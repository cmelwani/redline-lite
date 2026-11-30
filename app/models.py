"""Request and response bodies (the API's public shape).

Kept separate from the store's types so storage can change without
changing the API, and vice versa.
"""

from datetime import datetime

from pydantic import BaseModel, Field

from app.store import Document


class CreateDocumentRequest(BaseModel):
    text: str
    title: str | None = Field(default=None, max_length=200)


class DocumentOut(BaseModel):
    id: str
    title: str
    version: int
    text: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, doc: Document) -> "DocumentOut":
        return cls(
            id=doc.id,
            title=doc.title,
            version=doc.version,
            text=doc.text,
            created_at=doc.created_at,
            updated_at=doc.updated_at,
        )


class DocumentSummaryOut(BaseModel):
    """A document without its text: lists stay small when documents are 10MB."""

    id: str
    title: str
    version: int
    length: int
    updated_at: datetime

    @classmethod
    def of(cls, doc: Document) -> "DocumentSummaryOut":
        return cls(
            id=doc.id,
            title=doc.title,
            version=doc.version,
            length=len(doc.text),
            updated_at=doc.updated_at,
        )
