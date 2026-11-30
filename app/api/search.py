"""Search: phrase queries over one, several, or all documents (read-only)."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.documents import StoreDep
from app.core.search import DEFAULT_LIMIT, MAX_LIMIT
from app.models import SearchResponse

router = APIRouter(prefix="/documents", tags=["search"])

# Shared query parameters; bad values become 400 INVALID_PAYLOAD.
QueryText = Annotated[str, Query(min_length=1, max_length=1000, description="Words or a phrase")]
Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
Offset = Annotated[int, Query(ge=0)]


@router.get("/search")
def search_documents(
    q: QueryText,
    store: StoreDep,
    document_ids: Annotated[
        str | None, Query(description="Comma-separated ids; omit to search all documents")
    ] = None,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> SearchResponse:
    ids = parse_ids(document_ids) if document_ids is not None else None
    return SearchResponse.of(store.search(q, ids, limit=limit, offset=offset))


@router.get("/{document_id}/search")
def search_document(
    document_id: str,
    q: QueryText,
    store: StoreDep,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> SearchResponse:
    return SearchResponse.of(store.search(q, [document_id], limit=limit, offset=offset))


def parse_ids(raw: str) -> list[str]:
    """ "doc_1, doc_2,,doc_1" -> ["doc_1", "doc_2"]: trimmed, no blanks, no repeats."""
    return list(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))
