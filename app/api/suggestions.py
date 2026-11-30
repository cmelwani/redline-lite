"""Suggestions (tracked changes): every edit is proposed, then accepted or rejected.

Creating a suggestion never changes the document. Accepting one applies it as
a new version, credited to whoever suggested it, with the reviewer recorded.
This holds for people and agents alike.
"""

from typing import Literal

from fastapi import APIRouter, Query, Response, status

from app.api.documents import IfMatch, StoreDep, etag, parse_if_match
from app.models import (
    AcceptSuggestionResponse,
    AppliedChangeOut,
    ChangesRequest,
    CreateSuggestionsResponse,
    DocumentOut,
    ResolveSuggestionRequest,
    SuggestionOut,
)

router = APIRouter(prefix="/documents/{document_id}/suggestions", tags=["suggestions"])


@router.post("", status_code=status.HTTP_201_CREATED)
def create_suggestions(
    document_id: str,
    body: ChangesRequest,
    store: StoreDep,
    if_match: IfMatch = None,
) -> CreateSuggestionsResponse:
    """Propose changes against the version in If-Match. All valid, or none saved."""
    created, preview = store.suggest(
        document_id,
        parse_if_match(if_match),
        [c.to_engine() for c in body.changes],
        author=body.author,
        author_type=body.author_type,
        note=body.note,
    )
    return CreateSuggestionsResponse(
        suggestions=[SuggestionOut.of(s) for s in created], preview=preview
    )


@router.get("")
def list_suggestions(
    document_id: str,
    store: StoreDep,
    status: Literal["pending", "accepted", "rejected", "outdated", "all"] = Query("pending"),
) -> list[SuggestionOut]:
    found = store.suggestions(document_id, None if status == "all" else status)
    return [SuggestionOut.of(s) for s in found]


@router.post("/{suggestion_id}/accept")
def accept_suggestion(
    document_id: str,
    suggestion_id: str,
    body: ResolveSuggestionRequest,
    response: Response,
    store: StoreDep,
    if_match: IfMatch = None,
) -> AcceptSuggestionResponse:
    """Apply the suggestion as a new version; returns the updated document.

    If-Match = the version the reviewer was looking at when they approved.
    """
    doc, suggestion, applied = store.accept(
        document_id, suggestion_id, body.reviewer, parse_if_match(if_match)
    )
    response.headers["ETag"] = etag(doc)
    return AcceptSuggestionResponse(
        **DocumentOut.of(doc).model_dump(),
        suggestion=SuggestionOut.of(suggestion),
        applied=[AppliedChangeOut.of(a) for a in applied],
    )


@router.post("/{suggestion_id}/reject")
def reject_suggestion(
    document_id: str, suggestion_id: str, body: ResolveSuggestionRequest, store: StoreDep
) -> SuggestionOut:
    return SuggestionOut.of(store.reject(document_id, suggestion_id, body.reviewer))
