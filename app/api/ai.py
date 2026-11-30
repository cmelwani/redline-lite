"""POST /documents/{id}/suggestions/ai: Claude proposes redlines as pending suggestions."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.ai import AI_AUTHOR, MAX_DOCUMENT_CHARS, Suggester, get_suggester, resolve_in_selection
from app.api.documents import IfMatch, StoreDep, parse_if_match
from app.errors import (
    AiSuggestionFailedError,
    AmbiguousMatchError,
    DocumentTooLargeForAiError,
    InvalidPayloadError,
    InvalidRangeError,
    OverlappingChangesError,
    TextNotFoundError,
)
from app.models import AiSuggestRequest, CreateSuggestionsResponse, SuggestionOut

router = APIRouter(prefix="/documents/{document_id}/suggestions", tags=["ai"])

SuggesterDep = Annotated[Suggester, Depends(get_suggester)]

# Engine errors caused by the model's output, not by the client's request.
AI_OUTPUT_ERRORS = (
    TextNotFoundError,
    AmbiguousMatchError,
    OverlappingChangesError,
    InvalidRangeError,
    InvalidPayloadError,
)


@router.post("/ai", status_code=status.HTTP_201_CREATED)
def suggest_with_ai(
    document_id: str,
    body: AiSuggestRequest,
    response: Response,
    store: StoreDep,
    suggester: SuggesterDep,
    if_match: IfMatch = None,
) -> CreateSuggestionsResponse:
    """Ask Claude for redlines. They're saved as pending agent suggestions, never applied.

    If-Match is checked before calling the model, so a stale client doesn't pay
    for a model call whose suggestions would be rejected anyway.
    """
    expected = parse_if_match(if_match)
    doc = store.get_at(document_id, expected)

    selection = None
    if body.selection is not None:
        selection = (body.selection.start, body.selection.end)
        if not 0 <= selection[0] < selection[1] <= len(doc.text):
            raise InvalidRangeError(
                f"Selection {selection[0]}-{selection[1]} is empty or outside the document "
                f"(length {len(doc.text)})",
                details={"start": selection[0], "end": selection[1], "length": len(doc.text)},
            )
    elif len(doc.text) > MAX_DOCUMENT_CHARS:
        raise DocumentTooLargeForAiError(
            f"Document is too long to send to the AI at once ({len(doc.text)} characters, "
            f"max {MAX_DOCUMENT_CHARS}); select a passage",
            details={"length": len(doc.text), "max": MAX_DOCUMENT_CHARS},
        )

    proposed = suggester.propose(doc.text, body.instruction, selection)
    if not proposed:
        response.status_code = status.HTTP_200_OK  # nothing created
        return CreateSuggestionsResponse(suggestions=[], preview=doc.text)

    try:
        changes = (
            resolve_in_selection(doc.text, selection, proposed)
            if selection is not None
            else [p.to_change() for p in proposed]
        )
        created, preview = store.suggest(
            document_id,
            expected,
            changes,
            author=AI_AUTHOR,
            author_type="agent",
            notes=[p.rationale for p in proposed],
        )
    except AI_OUTPUT_ERRORS as e:
        # The model quoted text that isn't there, or is ambiguous, etc. Nothing
        # was saved (all or nothing); report it as a bad upstream answer.
        raise AiSuggestionFailedError(
            "The AI's suggestions could not be applied to this document",
            details={"cause": e.error_code, "message": e.message, **(e.details or {})},
        ) from e

    return CreateSuggestionsResponse(
        suggestions=[SuggestionOut.of(s) for s in created], preview=preview
    )
