"""Neutral facts about exact text, shared by the change engine and search.

Both build on these definitions, so "the n-th occurrence of X" means the
same thing everywhere: a search hit can be sent back as a change target.
"""

from bisect import bisect_left, bisect_right

from app.core.tokenizer import WORD


def find_all(text: str, sub: str) -> list[int]:
    """Start of every exact, case-sensitive, non-overlapping match, left to right.

    str.find is a fast C scan, so this is O(len(text)) for typical inputs.
    """
    positions = []
    start = text.find(sub)
    while start != -1:
        positions.append(start)
        start = text.find(sub, start + len(sub))
    return positions


def find_all_overlapping(text: str, sub: str) -> list[int]:
    """Includes searching for overlapping matches.

    Used for 'context': a context that occurs twice must be ambigiuous even when
    the two occurrences share text.
    """
    positions = []
    start = text.find(sub)
    while start != -1:
        positions.append(start)
        start = text.find(sub, start + 1)
    return positions


def occurrence_in(positions: list[int], start: int) -> int | None:
    """Which occurrence (1-based) begins at `start`, given find_all's positions."""
    i = bisect_left(positions, start)
    if i < len(positions) and positions[i] == start:
        return i + 1
    return None


def snippet_bounds(
    text: str, start: int, end: int, positions: list[int], radius: int
) -> tuple[int, int]:
    """Character bounds of a snippet around text[start:end].

    - About `radius` characters on each side.
    - Stops short of neighbouring occurrences of the same text (`positions`),
      so the snippet contains it exactly once and is valid to send back as
      `context` in a change request.
    - Never cuts a word in half, and trims outer whitespace.
    """
    length = end - start
    i = bisect_left(positions, start)
    prev_end = positions[i - 1] + length if i > 0 else 0
    j = bisect_right(positions, start)
    next_start = positions[j] if j < len(positions) else len(text)

    lo = min(start, max(prev_end, start - radius))
    hi = max(end, min(next_start, end + radius))

    if 0 < lo < start and _is_word(text[lo - 1]) and _is_word(text[lo]):
        while lo < start and _is_word(text[lo]):
            lo += 1
    if end < hi < len(text) and _is_word(text[hi - 1]) and _is_word(text[hi]):
        while hi > end and _is_word(text[hi - 1]):
            hi -= 1

    while lo < start and text[lo].isspace():
        lo += 1
    while hi > end and text[hi - 1].isspace():
        hi -= 1
    return lo, hi


def _is_word(char: str) -> bool:
    return WORD.match(char) is not None
