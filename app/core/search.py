"""Search engine: phrase queries over one or more documents.

Pure logic, like the change engine: no FastAPI, no storage. The caller
passes the index and the documents to search; this module finds matches,
ranks them, paginates them, and describes each one with exact facts.

Matching is forgiving (whole words, any case, any separators between words).
Reporting is exact (original text, character positions, occurrence counted
like the change engine counts it), so a result can be turned into an edit.
"""

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple

from app.core.index import InvertedIndex
from app.core.text import find_all, occurrence_in, snippet_bounds
from app.core.tokenizer import query_terms, tokenize
from app.errors import InvalidPayloadError

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
SNIPPET_RADIUS = 60  # characters on each side of a match


# ---------- Types ----------


class SearchableDoc(NamedTuple):
    text: str
    version: int


@dataclass(frozen=True)
class SearchHit:
    document_id: str
    version: int
    matched_text: str  # exact original characters, original case
    start: int  # character span in the document
    end: int
    occurrence: int | None  # n-th exact occurrence of matched_text (as the change engine counts)
    snippet: str  # exact document text around the match, containing it once
    snippet_start: int  # where the snippet begins, so a UI can highlight the match


@dataclass(frozen=True)
class SearchPage:
    query: str
    total: int  # matches across all pages
    limit: int
    offset: int
    hits: list[SearchHit]


# doc_id -> character spans (start, end) of each phrase match, in document order
Matches = dict[str, list[tuple[int, int]]]


# ---------- Public entry points ----------


def search(
    index: InvertedIndex,
    docs: Mapping[str, SearchableDoc],
    query: str,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> SearchPage:
    """Search `docs` (one, several, or all documents) using the index."""
    terms = require_terms(query)
    matches = phrase_matches_from_index(index, terms, docs)
    return build_page(docs, query, matches, limit, offset)


def scan_search(
    docs: Mapping[str, SearchableDoc],
    query: str,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> SearchPage:
    """The same search by reading every document. Reference for tests and benchmarks."""
    terms = require_terms(query)
    matches = phrase_matches_by_scan(docs, terms)
    return build_page(docs, query, matches, limit, offset)


def require_terms(query: str) -> list[str]:
    terms = query_terms(query)
    if not terms:
        raise InvalidPayloadError("Query must contain at least one word", details={"query": query})
    return terms


# ---------- Finding matches ----------


def phrase_matches_from_index(
    index: InvertedIndex, terms: list[str], docs: Mapping[str, SearchableDoc]
) -> Matches:
    """Phrase matches via the index: term k must sit at position p + k."""
    matches: Matches = {}
    for doc_id, first_positions in index.postings(terms[0]).items():
        if doc_id not in docs:
            continue  # outside the requested scope

        # Positions of every later term in this document, as sets for O(1) checks.
        later = [set(index.postings(term).get(doc_id, ())) for term in terms[1:]]
        if not all(later):
            continue  # some term never appears in this document

        spans = []
        next_free = 0  # matches don't overlap, like find_all
        for p in first_positions:
            if p < next_free:
                continue
            if all(p + k in positions for k, positions in enumerate(later, start=1)):
                start, _ = index.span(doc_id, p)
                _, end = index.span(doc_id, p + len(terms) - 1)
                spans.append((start, end))
                next_free = p + len(terms)
        if spans:
            matches[doc_id] = spans
    return matches


def phrase_matches_by_scan(docs: Mapping[str, SearchableDoc], terms: list[str]) -> Matches:
    """Phrase matches by tokenizing every document: a sliding window of len(terms) words."""
    matches: Matches = {}
    for doc_id, doc in docs.items():
        window: deque = deque(maxlen=len(terms))
        spans = []
        for token in tokenize(doc.text):
            window.append(token)
            if len(window) == len(terms) and all(
                w.term == t for w, t in zip(window, terms, strict=True)
            ):
                spans.append((window[0].start, window[-1].end))
                window.clear()  # non-overlapping
        if spans:
            matches[doc_id] = spans
    return matches


# ---------- Ranking, pagination, and describing hits ----------


def build_page(
    docs: Mapping[str, SearchableDoc],
    query: str,
    matches: Matches,
    limit: int,
    offset: int,
) -> SearchPage:
    # Documents with more matches first (ties by id); within a document, by position.
    ranked = sorted(matches, key=lambda doc_id: (-len(matches[doc_id]), doc_id))
    ordered = [(doc_id, start, end) for doc_id in ranked for start, end in matches[doc_id]]

    # Only the hits on this page get the expensive details (occurrence, snippet).
    occurrences: dict[tuple[str, str], list[int]] = {}  # computed once per distinct text
    hits = []
    for doc_id, start, end in ordered[offset : offset + limit]:
        doc = docs[doc_id]
        matched = doc.text[start:end]
        positions = occurrences.get((doc_id, matched))
        if positions is None:
            positions = occurrences[(doc_id, matched)] = find_all(doc.text, matched)
        lo, hi = snippet_bounds(doc.text, start, end, positions, SNIPPET_RADIUS)
        hits.append(
            SearchHit(
                document_id=doc_id,
                version=doc.version,
                matched_text=matched,
                start=start,
                end=end,
                occurrence=occurrence_in(positions, start),
                snippet=doc.text[lo:hi],
                snippet_start=lo,
            )
        )

    return SearchPage(query=query, total=len(ordered), limit=limit, offset=offset, hits=hits)
