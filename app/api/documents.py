from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response, status

from app.errors import InvalidPayloadError, PreconditionRequiredError
from app.models import (
    AppliedChangeOut,
    ChangesRequest,
    CreateDocumentRequest,
    DocumentOut,
    DocumentSummaryOut,
    EditDocumentResponse,
    HistoryEntryOut,
    HistoryOut,
    SuggestionOut,
)
from app.store import Document, DocumentStore, get_store

router = APIRouter(prefix="/documents", tags=["documents"])

StoreDep = Annotated[DocumentStore, Depends(get_store)]
IfMatch = Annotated[str | None, Header()]


def etag(doc: Document) -> str:
    """Strong ETag = the document's version. A client echoes it in If-Match."""
    return f'"{doc.version}"'


def parse_if_match(value: str | None) -> int:
    """The version a request is based on, from an If-Match header like "3"."""
    if value is None:
        raise PreconditionRequiredError(
            "If-Match header is required: send the ETag from GET /documents/{id}"
        )
    v = value.strip()
    inner = v[1:-1]
    if len(v) >= 3 and v[0] == v[-1] == '"' and inner.isascii() and inner.isdigit():
        return int(inner)
    raise InvalidPayloadError('If-Match must be an ETag like "3"', details={"if_match": value})


@router.get("")
def list_documents(store: StoreDep) -> list[DocumentSummaryOut]:
    return [DocumentSummaryOut.of(d) for d in store.all()]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_document(
    body: CreateDocumentRequest, response: Response, store: StoreDep
) -> DocumentOut:
    doc = store.create(body.text, title=body.title, author=body.author)
    response.headers["ETag"] = etag(doc)
    response.headers["Location"] = f"/documents/{doc.id}"
    return DocumentOut.of(doc)


# NOTE: /documents/search (step 3) must be registered above this route.
@router.get("/{document_id}")
def get_document(document_id: str, response: Response, store: StoreDep) -> DocumentOut:
    doc = store.get(document_id)
    response.headers["ETag"] = etag(doc)
    return DocumentOut.of(doc)


@router.patch("/{document_id}")
def edit_document(
    document_id: str,
    body: ChangesRequest,
    response: Response,
    store: StoreDep,
    if_match: IfMatch = None,
) -> EditDocumentResponse:
    """Edit in one call: the author suggests and accepts their own changes.

    One new version for the whole batch, recorded in history like any accept.
    Agents get 403 AGENT_MUST_SUGGEST: they must use POST .../suggestions.
    """
    doc, suggestions, applied = store.edit(
        document_id,
        parse_if_match(if_match),
        [c.to_engine() for c in body.changes],
        author=body.author,
        author_type=body.author_type,
        note=body.note,
    )
    response.headers["ETag"] = etag(doc)
    return EditDocumentResponse(
        **DocumentOut.of(doc).model_dump(),
        suggestions=[SuggestionOut.of(s) for s in suggestions],
        applied=[AppliedChangeOut.of(a) for a in applied],
    )


@router.get("/{document_id}/history")
def get_history(document_id: str, store: StoreDep) -> HistoryOut:
    """Every version, oldest first: who suggested each change and who accepted it."""
    return HistoryOut(
        document_id=document_id,
        versions=[HistoryEntryOut.of(e) for e in store.history(document_id)],
    )
