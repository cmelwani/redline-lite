"""In-memory document storage. Swappable for a database later (see README).

Documents are immutable snapshots: an update builds a new Document and swaps
it in under the lock, so a reader never sees a half-applied change.
"""

import itertools
import threading
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from app.core.changes import Change, ChangeResult, apply_changes
from app.errors import DocumentNotFoundError, VersionConflictError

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

    def all(self) -> list[Document]:
        """Every document, most recently updated first."""
        with self._lock:
            docs = list(self._docs.values())
        return sorted(docs, key=lambda d: d.updated_at, reverse=True)

    def apply(
        self, doc_id: str, expected_version: int, changes: list[Change]
    ) -> tuple[Document, ChangeResult]:
        """Apply a batch if the document is still at `expected_version`.

        Check-and-write happens under one lock, so two clients that read the
        same version can't both win: the second gets VERSION_CONFLICT.
        """
        with self._lock:
            doc = self._find(doc_id)
            if doc.version != expected_version:
                raise VersionConflictError(
                    f"Document is at version {doc.version}; "
                    f"the request was based on version {expected_version}",
                    details={
                        "current_version": doc.version,
                        "expected_version": expected_version,
                    },
                )
            result = apply_changes(doc.text, changes)  # raises before anything is saved
            new = replace(
                doc,
                text=result.text,
                version=doc.version + 1,
                updated_at=datetime.now(UTC),
            )
            self._docs[doc_id] = new
            return new, result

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
