import random
import time

from app.core.changes import Change, RangeTarget, TextTarget, apply_changes
from app.core.remap import Remapper

TEXT = "0123456789"


def remap(start, end, *edits, text=TEXT):
    """Where [start, end) lands after applying range edits (start, end, replacement)."""
    result = apply_changes(text, [Change(RangeTarget(s, e), r) for s, e, r in edits])
    return Remapper(result.applied).remap(start, end)


def test_span_before_change_keeps_position():
    assert remap(0, 2, (5, 6, "XYZ")) == (0, 2)


def test_span_after_change_shifts_by_its_delta():
    assert remap(7, 9, (2, 3, "XYZ")) == (9, 11)  # +2
    assert remap(7, 9, (2, 5, "")) == (4, 6)  # -3


def test_shifts_add_up_across_changes():
    assert remap(8, 9, (0, 1, "AA"), (3, 5, "")) == (7, 8)  # +1 -2


def test_overlap_returns_none():
    assert remap(2, 5, (4, 6, "X")) is None
    assert remap(2, 5, (0, 3, "X")) is None
    assert remap(3, 4, (2, 6, "X")) is None  # inside


def test_touching_is_not_overlapping():
    assert remap(0, 3, (3, 5, "X")) == (0, 3)  # ends where change starts
    assert remap(5, 7, (3, 5, "XYZ")) == (6, 8)  # starts where change ends


def test_insertion_inside_span_overlaps():
    assert remap(2, 6, (4, 4, "X")) is None


def test_empty_span_at_change_start_stays_before():
    assert remap(3, 3, (3, 5, "X")) == (3, 3)


def test_empty_span_and_empty_change_at_same_point_stays_before():
    assert remap(3, 3, (3, 3, "X")) == (3, 3)
    assert remap(3, 3, (1, 2, "AB"), (3, 3, "X")) == (4, 4)  # earlier shift still counts


def test_empty_span_at_change_end_moves_after():
    assert remap(5, 5, (3, 5, "XYZ")) == (6, 6)


# ---------- Same answers as the obvious O(k) loop, on random inputs ----------


def reference(start, end, applied):
    """The straightforward per-change scan the bisect version replaces."""
    shift = 0
    for c in sorted(applied, key=lambda a: (a.start, a.end)):
        if end <= c.start:
            break
        if start >= c.end:
            shift += (c.new_end - c.new_start) - (c.end - c.start)
            continue
        return None
    return start + shift, end + shift


def test_matches_reference_on_random_edits():
    rng = random.Random(7)
    text = "x" * 60
    for _ in range(500):
        # Random non-overlapping edits: pick sorted cut points, pair them up.
        points = sorted(rng.sample(range(61), rng.randrange(0, 12)))
        edits = [
            (points[i], points[i + 1] if rng.random() < 0.7 else points[i], "y" * rng.randrange(4))
            for i in range(0, len(points) - 1, 2)
        ]
        applied = apply_changes(text, [Change(RangeTarget(s, e), r) for s, e, r in edits]).applied
        remapper = Remapper(applied)
        for _ in range(20):
            s = rng.randrange(61)
            e = s if rng.random() < 0.3 else rng.randrange(s, 61)
            assert remapper.remap(s, e) == reference(s, e, applied), (edits, s, e)


# ---------- Performance: the case that used to be O(spans x changes) ----------


def test_remap_after_huge_accept_is_fast():
    text = "The Customer shall pay. " * 420_000  # ~10MB
    result = apply_changes(text, [Change(TextTarget("Customer", occurrence="all"), "Client")])
    assert len(result.applied) == 420_000

    started = time.perf_counter()
    remapper = Remapper(result.applied)
    step = len(text) // 1000
    for i in range(0, len(text) - 30, step):
        remapper.remap(i + 19, i + 22)  # "pay", after a change each time
    elapsed = time.perf_counter() - started
    assert elapsed < 2  # was ~7.8s with the per-change loop; record real number in README
