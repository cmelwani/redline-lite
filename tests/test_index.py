import time

from app.core.index import InvertedIndex

MSA = "The Customer shall pay. The customer may audit."
NDA = "Confidential Information stays confidential."


def make_index() -> InvertedIndex:
    index = InvertedIndex()
    index.index_document("msa", MSA)
    index.index_document("nda", NDA)
    return index


def test_postings_record_word_positions_per_document():
    index = make_index()
    assert {doc: list(p) for doc, p in index.postings("customer").items()} == {"msa": [1, 5]}
    assert list(index.postings("confidential")["nda"]) == [0, 3]


def test_terms_are_case_insensitive():
    index = make_index()
    assert index.postings("Customer") == {}  # lookups use the normalized form
    assert len(index.postings("customer")["msa"]) == 2  # "Customer" and "customer"


def test_spans_map_positions_back_to_original_text():
    index = make_index()
    for position in index.postings("customer")["msa"]:
        start, end = index.span("msa", position)
        assert MSA[start:end] in ("Customer", "customer")
    assert index.span("msa", 1) == (4, 12)


def test_unknown_term_has_no_postings():
    assert make_index().postings("vendor") == {}


def test_word_count_and_membership():
    index = make_index()
    assert index.word_count("msa") == 8
    assert "msa" in index and "sow" not in index


def test_remove_drops_every_entry_and_leaves_no_empty_terms():
    index = make_index()
    index.remove_document("msa")
    assert "msa" not in index
    assert index.postings("customer") == {}
    assert "customer" not in index._postings  # term gone entirely, not an empty dict
    assert "nda" in index.postings("confidential")


def test_remove_unknown_document_is_a_no_op():
    index = make_index()
    index.remove_document("missing")
    assert "msa" in index


def test_reindexing_replaces_old_entries():
    index = make_index()
    index.index_document("msa", "The Client shall pay.")
    assert index.postings("customer") == {}
    assert list(index.postings("client")["msa"]) == [1]
    assert index.word_count("msa") == 4


def test_indexing_a_large_document_is_fast():
    text = "The Customer shall pay all invoices within 30 days. " * 200_000  # ~10 MB
    index = InvertedIndex()
    start = time.perf_counter()
    index.index_document("big", text)
    elapsed = time.perf_counter() - start
    assert index.word_count("big") == 1_800_000
    assert len(index.postings("customer")["big"]) == 200_000
    assert elapsed < 5  # record the real number for the README
