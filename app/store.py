"""In-memory document storage. Swappable for a database later (see README).

Every edit is a suggestion first (tracked changes). Nothing changes a
document's text except accepting suggestions, and every accept appends a
history entry, so each version can be traced to who suggested it and who
accepted it. edit() is a shortcut, not a backdoor: the author suggests and
accepts in one step, through the same path, and agents may not use it.

Records are immutable snapshots: an update builds a new object and swaps it
in under the lock, so a reader never sees a half-applied change.
"""

import itertools
import threading
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal

from app.core.changes import AppliedChange, Change, RangeTarget, apply_changes
from app.core.index import InvertedIndex
from app.core.remap import Remapper
from app.core.search import DEFAULT_LIMIT, SearchableDoc, SearchPage, search
from app.errors import (
    AgentMustSuggestError,
    DocumentNotFoundError,
    InvalidPayloadError,
    SuggestionNotFoundError,
    SuggestionNotPendingError,
    VersionConflictError,
)

TITLE_MAX_CHARS = 80

# Asserted by the client for now; in production it comes from authentication
# (a user's session vs an agent's API key).
AuthorType = Literal["human", "agent"]

# pending: awaiting review. accepted: applied as a new version.
# rejected: declined. outdated: another accepted change rewrote its text.
SuggestionStatus = Literal["pending", "accepted", "rejected", "outdated"]


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    text: str
    version: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class SuggestedSpan:
    """Where a suggestion applies, in the document's CURRENT text while pending."""

    start: int
    end: int
    old_text: str  # always equals text[start:end] while the suggestion is pending


@dataclass(frozen=True)
class Suggestion:
    """One change from a request: a replacement for one or more spans.

    A text target with occurrence "all" resolves to many spans; they are
    accepted or rejected together.
    """

    id: str
    document_id: str
    spans: tuple[SuggestedSpan, ...]
    replacement: str
    author: str
    author_type: AuthorType
    note: str | None
    base_version: int  # the version it was made on
    created_at: datetime
    status: SuggestionStatus = "pending"
    resolved_by: str | None = None
    resolved_at: datetime | None = None


@dataclass(frozen=True)
class HistoryEntry:
    """One version of a document: how it came to be."""

    version: int
    created_at: datetime
    author: str | None  # who wrote the change (the suggester)
    author_type: AuthorType
    accepted_by: str | None  # who approved it (None for the first version)
    suggestion_ids: tuple[str, ...]  # the suggestions this version applied
    changes: tuple[AppliedChange, ...]  # index = position in suggestion_ids


def default_title(text: str) -> str:
    """First non-blank line, trimmed; a fallback when the client gives no title."""
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:TITLE_MAX_CHARS]
    return "Untitled"


class DocumentStore:
    def __init__(self) -> None:
        self._docs: dict[str, Document] = {}
        self._history: dict[str, list[HistoryEntry]] = {}
        # document id -> suggestion id -> suggestion (insertion order = creation order)
        self._suggestions: dict[str, dict[str, Suggestion]] = {}
        self._doc_ids = itertools.count(1)
        self._suggestion_ids = itertools.count(1)
        # FastAPI runs sync endpoints in a thread pool, so writes need a lock.
        self._lock = threading.Lock()
        self._index = InvertedIndex()

    # ---------- Documents ----------

    def create(self, text: str, title: str | None = None, author: str | None = None) -> Document:
        now = datetime.now(UTC)
        with self._lock:
            doc = Document(
                id=f"doc_{next(self._doc_ids)}",
                title=(title or "").strip() or default_title(text),
                text=text,
                version=1,
                created_at=now,
                updated_at=now,
            )
            self._docs[doc.id] = doc
            self._index.index_document(doc.id, text)
            self._suggestions[doc.id] = {}
            self._history[doc.id] = [
                HistoryEntry(
                    version=1,
                    created_at=now,
                    author=author,
                    author_type="human",
                    accepted_by=None,
                    suggestion_ids=(),
                    changes=(),
                )
            ]
            return doc

    def get(self, doc_id: str) -> Document:
        with self._lock:
            return self._find(doc_id)

    def all(self) -> list[Document]:
        """Every document, most recently updated first (ties: most recently created first)."""
        with self._lock:
            docs = list(self._docs.values())
        # sorted() is stable, so equal timestamps keep their input order; reverse
        # insertion order first so ties come out newest-created first.
        return sorted(reversed(docs), key=lambda d: d.updated_at, reverse=True)

    def search(
        self,
        query: str,
        document_ids: list[str] | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> SearchPage:
        """Search every document, or only `document_ids`. Current text only.

        Runs under the lock, so results come from one consistent state: never a
        document halfway through an accept, and positions match `version`.
        """
        with self._lock:
            if document_ids is None:
                scope = self._docs
            else:
                missing = [d for d in document_ids if d not in self._docs]
                if missing:
                    raise DocumentNotFoundError(
                        f"Document(s) not found: {', '.join(missing)}",
                        details={"document_ids": missing},
                    )
                scope = {d: self._docs[d] for d in document_ids}
            docs = {d: SearchableDoc(doc.text, doc.version) for d, doc in scope.items()}
            return search(self._index, docs, query, limit=limit, offset=offset)

    def history(self, doc_id: str) -> list[HistoryEntry]:
        with self._lock:
            self._find(doc_id)
            return list(self._history[doc_id])

    # ---------- Suggestions ----------

    def suggest(
        self,
        doc_id: str,
        expected_version: int,
        changes: list[Change],
        author: str,
        author_type: AuthorType = "human",
        note: str | None = None,
        notes: Sequence[str | None] | None = None,
    ) -> tuple[list[Suggestion], str]:
        """Record each change as a pending suggestion. The document is untouched.

        `note` applies to every suggestion; `notes` gives one per change instead
        (e.g. the AI's rationale for each). Returns the suggestions and a
        preview: the text as it would read with just these suggestions applied.
        """
        with self._lock:
            doc = self._find(doc_id)
            self._check_version(doc, expected_version)
            return self._suggest_locked(doc, changes, author, author_type, note, notes)

    def get_at(self, doc_id: str, expected_version: int) -> Document:
        """The document, if it is still at `expected_version` (else VERSION_CONFLICT)."""
        with self._lock:
            doc = self._find(doc_id)
            self._check_version(doc, expected_version)
            return doc

    def suggestions(self, doc_id: str, status: SuggestionStatus | None = None) -> list[Suggestion]:
        """A document's suggestions (all statuses if status is None), in creation order."""
        with self._lock:
            self._find(doc_id)
            return [
                s
                for s in self._suggestions[doc_id].values()
                if status is None or s.status == status
            ]

    def accept(
        self, doc_id: str, suggestion_id: str, reviewer: str, expected_version: int
    ) -> tuple[Document, Suggestion, list[AppliedChange]]:
        """Apply a pending suggestion as a new version and record it in history.

        The suggestion itself always applies cleanly (_remap_pending keeps its
        spans aligned). expected_version protects the REVIEWER: they approved
        it in the context of the version they saw, and nearby text may have
        changed since. A stale view is a VERSION_CONFLICT; refresh and re-check.
        """
        with self._lock:
            doc = self._find(doc_id)
            self._check_version(doc, expected_version)
            s = self._find_pending(doc_id, suggestion_id)
            new_doc, [accepted], applied = self._accept_locked(doc, [s], reviewer)
            return new_doc, accepted, applied

    def reject(self, doc_id: str, suggestion_id: str, reviewer: str) -> Suggestion:
        with self._lock:
            self._find(doc_id)
            s = self._find_pending(doc_id, suggestion_id)
            rejected = replace(
                s, status="rejected", resolved_by=reviewer, resolved_at=datetime.now(UTC)
            )
            self._suggestions[doc_id][s.id] = rejected
            return rejected

    def edit(
        self,
        doc_id: str,
        expected_version: int,
        changes: list[Change],
        author: str,
        author_type: AuthorType = "human",
        note: str | None = None,
    ) -> tuple[Document, list[Suggestion], list[AppliedChange]]:
        """Suggest and self-accept in one step: one new version for the whole batch.

        Same path as suggest + accept, so history is identical (the author is
        also the reviewer). Agents can't do this; they may only suggest.
        """
        if author_type == "agent":
            raise AgentMustSuggestError(
                "Agents can't edit directly. Propose the change with "
                f"POST /documents/{doc_id}/suggestions; a person accepts or rejects it.",
                details={"use": f"/documents/{doc_id}/suggestions"},
            )
        with self._lock:
            doc = self._find(doc_id)
            self._check_version(doc, expected_version)
            created, _ = self._suggest_locked(doc, changes, author, author_type, note)
            return self._accept_locked(doc, created, reviewer=author)

    # ---------- Internal: call with the lock held ----------

    def _suggest_locked(
        self,
        doc: Document,
        changes: list[Change],
        author: str,
        author_type: AuthorType,
        note: str | None,
        notes: Sequence[str | None] | None = None,
    ) -> tuple[list[Suggestion], str]:
        """Resolve changes to exact spans and save them as pending suggestions.

        Text targets are resolved now, against the version the client read,
        so a suggestion never depends on "the 2nd occurrence" staying the 2nd.
        Returns one suggestion per change, in request order, and the preview.
        """
        # Dry run: same validation as a real edit (not found, ambiguous,
        # overlapping...). Only the preview text is kept.
        result = apply_changes(doc.text, changes)

        spans_by_change: dict[int, list[SuggestedSpan]] = {}
        for a in result.applied:  # in request order, then by position
            spans_by_change.setdefault(a.index, []).append(
                SuggestedSpan(a.start, a.end, a.old_text)
            )

        now = datetime.now(UTC)
        created = []
        for index, spans in spans_by_change.items():
            replacement = changes[index].replacement
            if all(s.old_text == replacement for s in spans):
                raise InvalidPayloadError(
                    "Change does nothing: the replacement equals the current text",
                    details={"change_index": index},
                )
            created.append(
                Suggestion(
                    id=f"sug_{next(self._suggestion_ids)}",
                    document_id=doc.id,
                    spans=tuple(spans),
                    replacement=replacement,
                    author=author,
                    author_type=author_type,
                    note=notes[index] if notes is not None else note,
                    base_version=doc.version,
                    created_at=now,
                )
            )
        # Save only after every change validated: all or nothing.
        for s in created:
            self._suggestions[doc.id][s.id] = s
        return created, result.text

    def _accept_locked(
        self, doc: Document, suggestions: list[Suggestion], reviewer: str
    ) -> tuple[Document, list[Suggestion], list[AppliedChange]]:
        """Apply pending suggestions together as ONE new version.

        They must not overlap each other (true for one suggestion, and for a
        batch from one request, which the engine already checked).
        """
        changes: list[Change] = []
        owner: list[int] = []  # engine change index -> position in `suggestions`
        for i, s in enumerate(suggestions):
            for sp in s.spans:
                changes.append(Change(RangeTarget(sp.start, sp.end), s.replacement))
                owner.append(i)
        result = apply_changes(doc.text, changes)
        applied = [replace(a, index=owner[a.index]) for a in result.applied]

        now = datetime.now(UTC)
        new_doc = replace(doc, text=result.text, version=doc.version + 1, updated_at=now)
        self._docs[doc.id] = new_doc
        self._index.index_document(doc.id, new_doc.text)
        self._history[doc.id].append(
            HistoryEntry(
                version=new_doc.version,
                created_at=now,
                author=suggestions[0].author,
                author_type=suggestions[0].author_type,
                accepted_by=reviewer,
                suggestion_ids=tuple(s.id for s in suggestions),
                changes=tuple(applied),
            )
        )
        accepted = [
            replace(s, status="accepted", resolved_by=reviewer, resolved_at=now)
            for s in suggestions
        ]
        for s in accepted:
            self._suggestions[doc.id][s.id] = s
        self._remap_pending(doc.id, result.applied, now)
        return new_doc, accepted, applied

    def _remap_pending(self, doc_id: str, applied: list[AppliedChange], now: datetime) -> None:
        """Move every other pending suggestion onto the new text, or mark it outdated.

        O((k + S) log k) for k applied changes and S pending spans.
        """
        remapper = Remapper(applied)
        suggestions = self._suggestions[doc_id]
        for s in list(suggestions.values()):
            if s.status != "pending":
                continue
            moved = []
            for sp in s.spans:
                m = remapper.remap(sp.start, sp.end)
                if m is None:
                    suggestions[s.id] = replace(s, status="outdated", resolved_at=now)
                    break
                moved.append(SuggestedSpan(m[0], m[1], sp.old_text))
            else:
                suggestions[s.id] = replace(s, spans=tuple(moved))

    @staticmethod
    def _check_version(doc: Document, expected_version: int) -> None:
        if doc.version != expected_version:
            raise VersionConflictError(
                f"Document is at version {doc.version}; "
                f"the request was based on version {expected_version}",
                details={"current_version": doc.version, "expected_version": expected_version},
            )

    def _find(self, doc_id: str) -> Document:
        doc = self._docs.get(doc_id)
        if doc is None:
            raise DocumentNotFoundError(
                f"Document '{doc_id}' not found", details={"document_id": doc_id}
            )
        return doc

    def _find_pending(self, doc_id: str, suggestion_id: str) -> Suggestion:
        s = self._suggestions[doc_id].get(suggestion_id)
        if s is None:
            raise SuggestionNotFoundError(
                f"Suggestion '{suggestion_id}' not found on document '{doc_id}'",
                details={"document_id": doc_id, "suggestion_id": suggestion_id},
            )
        if s.status != "pending":
            raise SuggestionNotPendingError(
                f"Suggestion '{suggestion_id}' is {s.status}",
                details={"suggestion_id": suggestion_id, "status": s.status},
            )
        return s


_store = DocumentStore()


def get_store() -> DocumentStore:
    """FastAPI dependency; tests override it with a fresh store."""
    return _store
