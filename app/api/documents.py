from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response, status

from app.errors import InvalidPayloadError, PreconditionRequiredError
from app.models import (
    AppliedChangeOut,
    CreateDocumentRequest,
    DocumentOut,
    DocumentSummaryOut,
    PatchDocumentRequest,
    PatchDocumentResponse,
)
from app.store import Document, DocumentStore, get_store

router = APIRouter(prefix="/documents", tags=["documents"])

StoreDep = Annotated[DocumentStore, Depends(get_store)]


def etag(doc: Document) -> str:
    """Strong ETag = the document's version. A client echoes it in If-Match."""
    return f'"{doc.version}"'


def parse_if_match(value: str | None) -> int:
    """The version a write is based on, from an If-Match header like "3"."""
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
    doc = store.create(body.text, title=body.title)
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
def patch_document(
    document_id: str,
    body: PatchDocumentRequest,
    response: Response,
    store: StoreDep,
    if_match: Annotated[str | None, Header()] = None,
) -> PatchDocumentResponse:
    """Apply a batch of changes atomically. Requires If-Match (optimistic locking)."""
    expected = parse_if_match(if_match)
    doc, result = store.apply(document_id, expected, [c.to_engine() for c in body.changes])
    response.headers["ETag"] = etag(doc)
    return PatchDocumentResponse(
        **DocumentOut.of(doc).model_dump(),
        applied=[AppliedChangeOut.of(a) for a in result.applied],
    )
