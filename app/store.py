"""In-memory document storage. Swappable for a database later (see README).

Documents are immutable snapshots: an update builds a new Document and swaps
it in under the lock, so a reader never sees a half-applied change.
"""

import itertools
import threading
from dataclasses import dataclass
from datetime import UTC, datetime

from app.errors import DocumentNotFoundError

TITLE_MAX_CHARS = 80


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    text: str
    version: int
    created_at: datetime
    updated_at: datetime


def default_title(text: str) -> str:
    """First non-blank line, trimmed; a fallback when the client gives no title."""
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:TITLE_MAX_CHARS]
    return "Untitled"


class DocumentStore:
    def __init__(self) -> None:
        self._docs: dict[str, Document] = {}
        self._ids = itertools.count(1)
        # FastAPI runs sync endpoints in a thread pool, so writes need a lock.
        self._lock = threading.Lock()

    def create(self, text: str, title: str | None = None) -> Document:
        now = datetime.now(UTC)
        with self._lock:
            doc = Document(
                id=f"doc_{next(self._ids)}",
                title=(title or "").strip() or default_title(text),
                text=text,
                version=1,
                created_at=now,
                updated_at=now,
            )
            self._docs[doc.id] = doc
            return doc

    def get(self, doc_id: str) -> Document:
        with self._lock:
            return self._find(doc_id)

    def list(self) -> list[Document]:
        """Every document, most recently updated first."""
        with self._lock:
            docs = list(self._docs.values())
        return sorted(docs, key=lambda d: d.updated_at, reverse=True)

    def _find(self, doc_id: str) -> Document:
        doc = self._docs.get(doc_id)
        if doc is None:
            raise DocumentNotFoundError(
                f"Document '{doc_id}' not found", details={"document_id": doc_id}
            )
        return doc


_store = DocumentStore()


def get_store() -> DocumentStore:
    """FastAPI dependency; tests override it with a fresh store."""
    return _store
