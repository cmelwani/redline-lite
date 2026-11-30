"""Keep pending suggestions anchored when the document changes underneath them.

Pure logic. A suggestion's span [start, end) is in the CURRENT text. After an
accept changes the text, each span is moved using the accepted changes
(AppliedChange, positions in the OLD text):

  span entirely before a change  -> keeps its position
  span entirely after a change   -> shifts by that change's length delta
  they overlap                   -> None: the text the suggestion read is gone,
                                    so the suggestion becomes "outdated"

Touching is not overlapping: a span ending where a change starts is before
it; a span starting where a change ends is after it. An empty span (an
insertion point) at the same point as an empty change stays before it.

Cost: one sort to build for k changes (O(k log k)), then O(log k) per span,
so remapping S spans is O((k + S) log k) instead of O(S * k).
"""

from bisect import bisect_right
from collections.abc import Iterable

from app.core.changes import AppliedChange


class Remapper:
    def __init__(self, applied: Iterable[AppliedChange]) -> None:
        changes = sorted(applied, key=lambda a: (a.start, a.end))
        # Non-overlapping and sorted, so starts AND ends are both ascending.
        self._starts = [c.start for c in changes]
        self._ends = [c.end for c in changes]
        # _shift_before[i] = total length change of changes[0:i]
        self._shift_before = [0]
        for c in changes:
            delta = (c.new_end - c.new_start) - (c.end - c.start)
            self._shift_before.append(self._shift_before[-1] + delta)

    def remap(self, start: int, end: int) -> tuple[int, int] | None:
        # Changes ending at or before the span's start lie before it.
        i = bisect_right(self._ends, start)
        # Exception: an insertion point at the same spot as an empty change
        # stays before that change (at most one: two inserts at a point are
        # rejected by the engine), so don't count its shift.
        if start == end and i > 0 and self._starts[i - 1] == self._ends[i - 1] == start:
            i -= 1
        # The next change ends after the span's start; it must also start at
        # or after the span's end, or the two overlap.
        if i < len(self._starts) and self._starts[i] < end:
            return None
        shift = self._shift_before[i]
        return start + shift, end + shift
