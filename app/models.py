"""Request and response bodies (the API's public shape).

Kept separate from the engine's and store's types so either side can change
without breaking the other. Request models reject unknown fields, so a typo
like "replacment" is a 400 instead of a silent no-op.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from app.core.changes import (
    MAX_CHANGES_PER_BATCH,
    AppliedChange,
    Change,
    RangeTarget,
    TextTarget,
)
from app.store import Document


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------- Documents ----------


class CreateDocumentRequest(RequestModel):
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


# ---------- Changes ----------

Occurrence = Annotated[StrictInt, Field(ge=1)] | Literal["all"]


class TextTargetIn(RequestModel):
    text: str = Field(min_length=1)
    occurrence: Occurrence | None = None
    context: str | None = Field(default=None, min_length=1)


class RangeTargetIn(RequestModel):
    start: StrictInt = Field(ge=0)
    end: StrictInt = Field(ge=0)


class ChangeIn(RequestModel):
    # Only "replace" today: delete is replacement "", insert is an empty range.
    # Keeping the field leaves room for other operations without a new endpoint.
    operation: Literal["replace"] = "replace"
    target: TextTargetIn | RangeTargetIn
    replacement: str

    def to_engine(self) -> Change:
        t = self.target
        if isinstance(t, TextTargetIn):
            target = TextTarget(text=t.text, occurrence=t.occurrence, context=t.context)
        else:
            target = RangeTarget(start=t.start, end=t.end)
        return Change(target=target, replacement=self.replacement)


class PatchDocumentRequest(RequestModel):
    changes: list[ChangeIn] = Field(min_length=1, max_length=MAX_CHANGES_PER_BATCH)


class AppliedChangeOut(BaseModel):
    index: int
    start: int
    end: int
    new_start: int
    new_end: int
    old_text: str
    new_text: str

    @classmethod
    def of(cls, a: AppliedChange) -> "AppliedChangeOut":
        return cls.model_validate(a, from_attributes=True)


class PatchDocumentResponse(DocumentOut):
    applied: list[AppliedChangeOut]
