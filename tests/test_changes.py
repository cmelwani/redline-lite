import pytest

from app.core.changes import (
    MAX_CHANGES_PER_BATCH,
    Change,
    RangeTarget,
    TextTarget,
    apply_changes,
)
from app.errors import (
    AmbiguousMatchError,
    InvalidPayloadError,
    InvalidRangeError,
    OverlappingChangesError,
    TextNotFoundError,
)

TEXT = "The Customer shall pay the Customer fee within 30 days."


def replace(target: str, replacement: str, **options) -> Change:
    return Change(TextTarget(target, **options), replacement)


def replace_range(start: int, end: int, replacement: str) -> Change:
    return Change(RangeTarget(start, end), replacement)


# ---------- Text targets ----------


def test_single_match_is_replaced():
    result = apply_changes(TEXT, [replace("30 days", "45 days")])
    assert result.text == "The Customer shall pay the Customer fee within 45 days."
    [applied] = result.applied
    assert (applied.start, applied.end) == (47, 54)
    assert applied.old_text == "30 days"
    assert applied.new_text == "45 days"


def test_text_not_found():
    with pytest.raises(TextNotFoundError) as exc:
        apply_changes(TEXT, [replace("Vendor", "Supplier")])
    assert exc.value.details["change_index"] == 0


def test_multiple_matches_without_occurrence_is_ambiguous():
    with pytest.raises(AmbiguousMatchError) as exc:
        apply_changes(TEXT, [replace("Customer", "Client")])
    details = exc.value.details
    assert details["count"] == 2
    assert [m["occurrence"] for m in details["matches"]] == [1, 2]
    assert all("Customer" in m["context"] for m in details["matches"])


def test_occurrence_picks_the_nth_match():
    result = apply_changes(TEXT, [replace("Customer", "Client", occurrence=2)])
    assert result.text == "The Customer shall pay the Client fee within 30 days."


def test_occurrence_larger_than_count_is_not_found():
    with pytest.raises(TextNotFoundError):
        apply_changes(TEXT, [replace("Customer", "Client", occurrence=3)])


def test_occurrence_zero_is_invalid():
    with pytest.raises(InvalidPayloadError):
        apply_changes(TEXT, [replace("Customer", "Client", occurrence=0)])


def test_occurrence_all_replaces_every_match():
    result = apply_changes(TEXT, [replace("Customer", "Client", occurrence="all")])
    assert result.text == "The Client shall pay the Client fee within 30 days."
    assert len(result.applied) == 2


def test_matching_is_case_sensitive():
    with pytest.raises(TextNotFoundError):
        apply_changes(TEXT, [replace("customer", "client")])


def test_matches_do_not_overlap():
    result = apply_changes("aaa", [replace("aa", "b", occurrence="all")])
    assert result.text == "ba"


# ---------- Context ----------


def test_context_narrows_to_one_match():
    result = apply_changes(TEXT, [replace("Customer", "Client", context="the Customer fee")])
    assert result.text == "The Customer shall pay the Client fee within 30 days."


def test_context_that_matches_several_places_is_ambiguous():
    text = "a Customer b. a Customer c."
    with pytest.raises(AmbiguousMatchError):
        apply_changes(text, [replace("Customer", "Client", context="a Customer")])


def test_context_not_in_document_is_not_found():
    with pytest.raises(TextNotFoundError):
        apply_changes(TEXT, [replace("Customer", "Client", context="the Customer may")])


def test_context_must_contain_target():
    with pytest.raises(InvalidPayloadError):
        apply_changes(TEXT, [replace("Customer", "Client", context="shall pay")])


def test_context_and_occurrence_together_is_invalid():
    with pytest.raises(InvalidPayloadError):
        apply_changes(
            TEXT,
            [replace("Customer", "Client", occurrence=1, context="the Customer fee")],
        )


def test_ambiguous_match_context_can_be_sent_back():
    """The search -> edit loop: an AMBIGUOUS_MATCH context works as a change context."""
    with pytest.raises(AmbiguousMatchError) as exc:
        apply_changes(TEXT, [replace("Customer", "Client")])
    second = exc.value.details["matches"][1]["context"]
    result = apply_changes(TEXT, [replace("Customer", "Client", context=second)])
    assert result.text == "The Customer shall pay the Client fee within 30 days."


def test_empty_target_text_is_invalid():
    with pytest.raises(InvalidPayloadError):
        apply_changes(TEXT, [replace("", "x")])


def test_context_that_overlaps_itself_is_still_ambiguous():
    text = "Net 30 days, Net 30 days, Net"
    with pytest.raises(AmbiguousMatchError):
        apply_changes(text, [replace("30", "45", context="Net 30 days, Net")])


# ---------- Range targets ----------


def test_range_is_replaced():
    result = apply_changes(TEXT, [replace_range(0, 3, "This")])
    assert result.text.startswith("This Customer")


def test_empty_range_inserts():
    result = apply_changes(TEXT, [replace_range(0, 0, "NOTE: ")])
    assert result.text.startswith("NOTE: The Customer")


@pytest.mark.parametrize("start,end", [(-1, 3), (5, 2), (0, len(TEXT) + 1)])
def test_invalid_range(start, end):
    with pytest.raises(InvalidRangeError):
        apply_changes(TEXT, [replace_range(start, end, "x")])


def test_range_covering_whole_document():
    result = apply_changes(TEXT, [replace_range(0, len(TEXT), "")])
    assert result.text == ""


# ---------- Batches ----------


def test_overlapping_changes_are_rejected():
    with pytest.raises(OverlappingChangesError) as exc:
        apply_changes(
            TEXT,
            [
                replace("Customer shall", "Client must"),
                replace("shall pay", "must pay"),
            ],
        )
    assert sorted(exc.value.details["change_indexes"]) == [0, 1]


def test_same_text_targeted_twice_overlaps():
    with pytest.raises(OverlappingChangesError):
        apply_changes(TEXT, [replace("30 days", "45 days"), replace("30 days", "60 days")])


def test_two_inserts_at_same_point_overlap():
    with pytest.raises(OverlappingChangesError):
        apply_changes(TEXT, [replace_range(0, 0, "A"), replace_range(0, 0, "B")])


def test_adjacent_changes_are_allowed():
    result = apply_changes("abc", [replace_range(0, 1, "X"), replace_range(1, 2, "Y")])
    assert result.text == "XYc"


def test_batch_positions_refer_to_original_text():
    """Changes listed out of document order, with different lengths, all land correctly."""
    result = apply_changes(
        TEXT,
        [
            replace("30 days", "forty-five (45) days"),  # later in the text, gets longer
            replace("shall pay", "pays"),  # earlier, gets shorter
            replace("The", "This"),  # start of the text
        ],
    )
    assert result.text == "This Customer pays the Customer fee within forty-five (45) days."
    assert [a.index for a in result.applied] == [0, 1, 2]  # request order


def test_new_positions_point_at_new_text():
    result = apply_changes(
        TEXT,
        [
            replace("30 days", "forty-five (45) days"),
            replace("Customer", "Client", occurrence="all"),
        ],
    )
    for a in result.applied:
        assert result.text[a.new_start : a.new_end] == a.new_text
        assert TEXT[a.start : a.end] == a.old_text


def test_one_bad_change_fails_the_whole_batch():
    with pytest.raises(TextNotFoundError) as exc:
        apply_changes(TEXT, [replace("30 days", "45 days"), replace("Vendor", "Supplier")])
    assert exc.value.details["change_index"] == 1


def test_empty_batch_returns_text_unchanged():
    result = apply_changes(TEXT, [])
    assert result.text == TEXT
    assert result.applied == []


def test_batch_at_the_limit_is_allowed():
    text = "x" * MAX_CHANGES_PER_BATCH
    changes = [replace_range(i, i + 1, "y") for i in range(MAX_CHANGES_PER_BATCH)]
    assert apply_changes(text, changes).text == "y" * MAX_CHANGES_PER_BATCH


def test_batch_over_the_limit_is_rejected():
    changes = [replace_range(0, 0, "x")] * (MAX_CHANGES_PER_BATCH + 1)
    with pytest.raises(InvalidPayloadError) as exc:
        apply_changes(TEXT, changes)
    assert exc.value.details["max"] == MAX_CHANGES_PER_BATCH


# ---------- Performance ----------


def test_replace_all_on_large_text_is_fast():
    import time

    text = "The Customer shall pay. " * 500_000  # ~12 MB, 500k matches
    start = time.perf_counter()
    result = apply_changes(text, [replace("Customer", "Client", occurrence="all")])
    elapsed = time.perf_counter() - start
    assert result.text.count("Client") == 500_000
    assert elapsed < 5  # generous ceiling; record the real number for the README


def test_ambiguous_match_contexts_never_cut_a_word():
    text = "The Client shall pay the Client fee within 45 days. Either party may terminate."
    with pytest.raises(AmbiguousMatchError) as exc:
        apply_changes(text, [replace("Client", "Buyer")])
    for match in exc.value.details["matches"]:
        context = match["context"]
        start = text.index(context)
        end = start + len(context)
        assert start == 0 or not text[start - 1].isalnum() or not context[0].isalnum()
        assert end == len(text) or not text[end].isalnum() or not context[-1].isalnum()
        assert context.count("Client") == 1
