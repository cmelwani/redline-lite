from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.models import CreateDocumentRequest, DocumentOut, DocumentSummaryOut
from app.store import Document, DocumentStore, get_store

router = APIRouter(prefix="/documents", tags=["documents"])

StoreDep = Annotated[DocumentStore, Depends(get_store)]


def etag(doc: Document) -> str:
    """Strong ETag = the document's version. A client echoes it in If-Match."""
    return f'"{doc.version}"'


@router.get("")
def list_documents(store: StoreDep) -> list[DocumentSummaryOut]:
    return [DocumentSummaryOut.of(d) for d in store.list()]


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
