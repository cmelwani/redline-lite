"""Positional inverted index: term -> document -> word positions.

"Positional" means each posting records WHERE in the document a word occurs
(its word number), not just that it occurs. Phrase search then checks that
"information" sits at position p + 1 for some "confidential" at position p.

Storage is compact: positions and character spans are kept in `array('i')`
(4 bytes per number) rather than Python objects, so a 10MB document costs
tens of megabytes instead of hundreds.
"""

from array import array

from app.core.tokenizer import tokenize


class InvertedIndex:
    def __init__(self) -> None:
        # term -> doc_id -> word positions in that document, ascending
        self._postings: dict[str, dict[str, array]] = {}
        # doc_id -> character spans of every word, flat: [start0, end0, start1, end1, ...]
        self._spans: dict[str, array] = {}
        # doc_id -> the distinct terms it contains, so removal touches only those
        self._doc_terms: dict[str, list[str]] = {}

    # ---------- writes ----------

    def index_document(self, doc_id: str, text: str) -> None:
        """Add a document, or replace its entries if it is already indexed."""
        self.remove_document(doc_id)

        # Build this document's postings locally, then merge once:
        # fewer lookups into the big shared dict per word.
        local: dict[str, array] = {}
        spans = array("i")
        for position, (term, start, end) in enumerate(tokenize(text)):
            positions = local.get(term)
            if positions is None:
                positions = local[term] = array("i")
            positions.append(position)
            spans.append(start)
            spans.append(end)

        for term, positions in local.items():
            self._postings.setdefault(term, {})[doc_id] = positions
        self._spans[doc_id] = spans
        self._doc_terms[doc_id] = list(local)

    def remove_document(self, doc_id: str) -> None:
        """Drop every entry for a document. Does nothing if it isn't indexed."""
        terms = self._doc_terms.pop(doc_id, None)
        if terms is None:
            return
        del self._spans[doc_id]
        for term in terms:
            docs = self._postings[term]
            del docs[doc_id]
            if not docs:
                del self._postings[term]  # no empty entries left behind

    # ---------- reads ----------

    def postings(self, term: str) -> dict[str, array]:
        """doc_id -> word positions for one normalized term (empty if unknown)."""
        return self._postings.get(term, {})

    def span(self, doc_id: str, position: int) -> tuple[int, int]:
        """Character (start, end) of the word at `position` in a document."""
        spans = self._spans[doc_id]
        return spans[2 * position], spans[2 * position + 1]

    def word_count(self, doc_id: str) -> int:
        return len(self._spans[doc_id]) // 2

    def __contains__(self, doc_id: str) -> bool:
        return doc_id in self._spans
