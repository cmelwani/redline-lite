import time
from pathlib import Path

import pytest

from app.core.changes import Change, TextTarget, apply_changes
from app.core.index import InvertedIndex
from app.core.search import SearchableDoc, scan_search, search
from app.errors import InvalidPayloadError

CONTRACTS = Path(__file__).parent.parent / "samples" / "contracts"


def make(docs: dict[str, str]) -> tuple[InvertedIndex, dict[str, SearchableDoc]]:
    index = InvertedIndex()
    searchable = {}
    for doc_id, text in docs.items():
        index.index_document(doc_id, text)
        searchable[doc_id] = SearchableDoc(text, 1)
    return index, searchable


def run(docs: dict[str, str], query: str, **options):
    index, searchable = make(docs)
    return search(index, searchable, query, **options)


# ---------- Matching: forgiving ----------


def test_single_word_is_case_insensitive_and_reports_original_text():
    page = run({"d": "The Customer and the customer."}, "CUSTOMER")
    assert [h.matched_text for h in page.hits] == ["Customer", "customer"]
    assert (page.hits[0].start, page.hits[0].end) == (4, 12)


def test_phrase_matches_across_any_separators():
    page = run({"d": "Pay within 30-days, or 30\ndays, or 30   days."}, "30 days")
    assert [h.matched_text for h in page.hits] == ["30-days", "30\ndays", "30   days"]


def test_whole_words_only():
    page = run({"d": "Customers may audit."}, "customer")
    assert page.total == 0 and page.hits == []


def test_word_order_matters():
    assert run({"d": "within 30 days"}, "days 30").total == 0


def test_phrase_matches_do_not_overlap():
    page = run({"d": "the the the"}, "the the")
    assert page.total == 1


def test_query_without_words_is_invalid():
    with pytest.raises(InvalidPayloadError):
        run({"d": "text"}, "  !!! ")


# ---------- Reporting: exact ----------


def test_occurrence_counts_exact_text_like_the_change_engine():
    # "Customers" contains "Customer": the change engine counts it, so search must too.
    text = "Customers pay. The Customer signs. The customer reads."
    page = run({"d": text}, "customer")
    hit, lower = page.hits
    assert hit.matched_text == "Customer" and hit.occurrence == 2
    assert lower.matched_text == "customer" and lower.occurrence == 1


def test_snippet_is_exact_text_containing_the_match_once():
    text = ("Section 1. The Customer shall pay all invoices. " * 3).strip()
    page = run({"d": text}, "customer")
    for hit in page.hits:
        assert text[hit.snippet_start : hit.snippet_start + len(hit.snippet)] == hit.snippet
        assert hit.snippet.count(hit.matched_text) == 1
        assert hit.snippet_start <= hit.start and hit.end <= hit.snippet_start + len(hit.snippet)


def test_snippet_never_cuts_a_word():
    text = "alpha " * 30 + "Customer" + " omega" * 30
    [hit] = run({"d": text}, "customer").hits
    assert hit.snippet.startswith("alpha") and hit.snippet.endswith("omega")
    assert len(hit.snippet) <= len("Customer") + 2 * 60


def test_result_can_be_sent_straight_back_as_a_change():
    """The search -> edit loop: matched_text + occurrence, or snippet as context."""
    text = "The Customer shall pay the Customer fee within 30 days."
    page = run({"d": text}, "customer")
    second = page.hits[1]
    expected = text[: second.start] + "Client" + text[second.end :]

    by_occurrence = Change(TextTarget(second.matched_text, occurrence=second.occurrence), "Client")
    by_context = Change(TextTarget(second.matched_text, context=second.snippet), "Client")
    assert apply_changes(text, [by_occurrence]).text == expected
    assert apply_changes(text, [by_context]).text == expected


def test_hits_carry_document_id_and_version():
    index = InvertedIndex()
    index.index_document("d", "The Customer.")
    page = search(index, {"d": SearchableDoc("The Customer.", 7)}, "customer")
    assert (page.hits[0].document_id, page.hits[0].version) == ("d", 7)


# ---------- Scope, ranking, pagination ----------

DOCS = {
    "a": "Customer. Customer.",
    "b": "Customer. Customer. Customer.",
    "c": "Customer.",
    "d": "Nothing here.",
}


def test_documents_ranked_by_match_count_then_position():
    page = run(DOCS, "customer")
    assert [h.document_id for h in page.hits] == ["b", "b", "b", "a", "a", "c"]
    assert [h.start for h in page.hits[:3]] == [0, 10, 20]


def test_scope_limits_which_documents_are_searched():
    index, searchable = make(DOCS)
    page = search(index, {k: searchable[k] for k in ("a", "c")}, "customer")
    assert {h.document_id for h in page.hits} == {"a", "c"}


def test_pagination():
    page = run(DOCS, "customer", limit=2, offset=2)
    assert page.total == 6
    assert [(h.document_id, h.start) for h in page.hits] == [("b", 20), ("a", 0)]


def test_offset_past_the_end_returns_no_hits_but_keeps_total():
    page = run(DOCS, "customer", offset=50)
    assert page.total == 6 and page.hits == []


# ---------- The index gives the same answers as a full scan ----------


@pytest.mark.parametrize(
    "query",
    [
        "customer",
        "Customer shall pay",
        "confidential information",
        "30 days",
        "twelve 12 months",
        "the",
        "provider",
        "agreement",
        "no such phrase",
    ],
)
def test_index_and_scan_agree_on_sample_contracts(query):
    texts = {p.stem: p.read_text() for p in sorted(CONTRACTS.glob("*.txt"))}
    index, searchable = make(texts)
    assert search(index, searchable, query, limit=100) == scan_search(searchable, query, limit=100)


def test_repeated_searches_use_the_index_and_are_faster_than_scanning():
    text = "The Customer shall pay all invoices within 30 days. " * 200_000  # ~10 MB
    index, searchable = make({"big": text})

    start = time.perf_counter()
    for _ in range(5):
        indexed = search(index, searchable, "invoices within 30 days")
    index_time = (time.perf_counter() - start) / 5

    start = time.perf_counter()
    scanned = scan_search(searchable, "invoices within 30 days")
    scan_time = time.perf_counter() - start

    assert indexed == scanned
    assert indexed.total == 200_000
    assert index_time < scan_time  # record both numbers for the README
