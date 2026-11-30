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
from app.core.search import SearchHit, SearchPage
from app.store import AuthorType, Document, HistoryEntry, Suggestion, SuggestionStatus


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------- Documents ----------


class CreateDocumentRequest(RequestModel):
    text: str
    title: str | None = Field(default=None, max_length=200)
    author: str | None = Field(default=None, max_length=200)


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


class ChangesRequest(RequestModel):
    """Body for both POST .../suggestions (propose) and PATCH /documents/{id} (edit)."""

    changes: list[ChangeIn] = Field(min_length=1, max_length=MAX_CHANGES_PER_BATCH)
    author: str = Field(min_length=1, max_length=200)
    author_type: AuthorType = "human"
    note: str | None = Field(default=None, max_length=2000)


class SelectionIn(RequestModel):
    start: StrictInt = Field(ge=0)
    end: StrictInt = Field(ge=0)


class AiSuggestRequest(RequestModel):
    instruction: str = Field(min_length=1, max_length=2000)
    selection: SelectionIn | None = None  # limit the AI to this range of the text


class ResolveSuggestionRequest(RequestModel):
    reviewer: str = Field(min_length=1, max_length=200)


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


class SuggestedSpanOut(BaseModel):
    start: int
    end: int
    old_text: str


class SuggestionOut(BaseModel):
    id: str
    document_id: str
    status: SuggestionStatus
    spans: list[SuggestedSpanOut]
    replacement: str
    author: str
    author_type: AuthorType
    note: str | None
    base_version: int
    created_at: datetime
    resolved_by: str | None
    resolved_at: datetime | None

    @classmethod
    def of(cls, s: Suggestion) -> "SuggestionOut":
        return cls.model_validate(s, from_attributes=True)


class CreateSuggestionsResponse(BaseModel):
    suggestions: list[SuggestionOut]
    preview: str  # the text with just these suggestions applied; nothing is saved


class AcceptSuggestionResponse(DocumentOut):
    suggestion: SuggestionOut
    applied: list[AppliedChangeOut]


class EditDocumentResponse(DocumentOut):
    suggestions: list[SuggestionOut]  # created and accepted in the same step
    applied: list[AppliedChangeOut]  # index = position in `suggestions`


# ---------- History ----------


class HistoryEntryOut(BaseModel):
    version: int
    created_at: datetime
    author: str | None
    author_type: AuthorType
    accepted_by: str | None
    suggestion_ids: list[str]
    changes: list[AppliedChangeOut]

    @classmethod
    def of(cls, e: HistoryEntry) -> "HistoryEntryOut":
        return cls.model_validate(e, from_attributes=True)


class HistoryOut(BaseModel):
    document_id: str
    versions: list[HistoryEntryOut]


# ---------- Search ----------


class SearchHitOut(BaseModel):
    document_id: str
    version: int  # the version these positions refer to
    matched_text: str  # exact original characters
    start: int
    end: int
    occurrence: int | None  # n-th exact occurrence of matched_text, as the change engine counts
    snippet: str  # exact text around the match, containing it once
    snippet_start: int  # where the snippet begins, so a UI can highlight the match

    @classmethod
    def of(cls, h: SearchHit) -> "SearchHitOut":
        return cls.model_validate(h, from_attributes=True)


class SearchResponse(BaseModel):
    query: str
    total: int  # matches across all pages
    limit: int
    offset: int
    hits: list[SearchHitOut]

    @classmethod
    def of(cls, page: SearchPage) -> "SearchResponse":
        return cls(
            query=page.query,
            total=page.total,
            limit=page.limit,
            offset=page.offset,
            hits=[SearchHitOut.of(h) for h in page.hits],
        )
