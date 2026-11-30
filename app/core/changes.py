"""Change engine: apply a batch of text changes to a document's text.

Pure logic: no FastAPI, no storage. Every position refers to the ORIGINAL
text the client read, so changes in one batch don't shift each other.
All-or-nothing: on any error nothing is returned, so nothing gets saved.

Algorithm (near-linear):
  1. resolve   each change to concrete spans    O(len(text)) per text target
  2. validate  sort spans, reject overlaps      O(k log k)
  3. build     the new text in one pass         O(len(text) + new text)
"""

from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

from app.core.text import find_all, find_all_overlapping, snippet_bounds
from app.errors import (
    AmbiguousMatchError,
    InvalidPayloadError,
    InvalidRangeError,
    OverlappingChangesError,
    TextNotFoundError,
)

MAX_CHANGES_PER_BATCH = 100  # each text target scans the document once
CONTEXT_RADIUS = 30  # characters on each side of a match in AMBIGUOUS_MATCH details
MAX_MATCHES_IN_ERROR = 10  # keep error responses small


# ---------- Input ----------


@dataclass(frozen=True)
class TextTarget:
    """Quote the text to change. Natural for people and LLMs."""

    text: str
    occurrence: int | Literal["all"] | None = None  # 1-based
    context: str | None = None  # surrounding text that pins down one match


@dataclass(frozen=True)
class RangeTarget:
    """Character offsets [start, end). Natural for a UI selection."""

    start: int
    end: int


@dataclass(frozen=True)
class Change:
    target: TextTarget | RangeTarget  # WHERE
    replacement: str  # WHAT goes there ("" deletes; an empty range inserts)


# ---------- Output ----------


@dataclass(frozen=True)
class AppliedChange:
    index: int  # which change in the request
    start: int  # span in the original text
    end: int
    new_start: int  # span in the new text
    new_end: int
    old_text: str
    new_text: str


@dataclass(frozen=True)
class ChangeResult:
    text: str
    applied: list[AppliedChange]


@dataclass(frozen=True)
class _Span:
    """One resolved edit: replace text[start:end] with replacement."""

    index: int
    start: int
    end: int
    replacement: str


# ---------- Entry point ----------


def apply_changes(text: str, changes: list[Change]) -> ChangeResult:
    if len(changes) > MAX_CHANGES_PER_BATCH:
        raise InvalidPayloadError(
            f"Too many changes: {len(changes)} (max {MAX_CHANGES_PER_BATCH} per request)",
            details={"count": len(changes), "max": MAX_CHANGES_PER_BATCH},
        )

    spans: list[_Span] = []
    for index, change in enumerate(changes):
        spans.extend(_resolve(text, index, change))

    spans.sort(key=lambda s: (s.start, s.end))
    _check_overlaps(spans)

    return _build(text, spans)


# ---------- 1. Resolve ----------


def _resolve(text: str, index: int, change: Change) -> list[_Span]:
    target = change.target

    if isinstance(target, RangeTarget):
        if not 0 <= target.start <= target.end <= len(text):
            raise InvalidRangeError(
                f"Range {target.start}-{target.end} is outside the document (length {len(text)})",
                details={
                    "change_index": index,
                    "start": target.start,
                    "end": target.end,
                    "length": len(text),
                },
            )
        return [_Span(index, target.start, target.end, change.replacement)]

    length = len(target.text)
    return [
        _Span(index, p, p + length, change.replacement)
        for p in _find_text_target(text, index, target)
    ]


def _find_text_target(text: str, index: int, target: TextTarget) -> list[int]:
    """The start position(s) a text target refers to, or raise."""
    if not target.text:
        raise InvalidPayloadError("Target text must not be empty", details={"change_index": index})
    if target.context is not None and target.occurrence is not None:
        raise InvalidPayloadError(
            "Use either occurrence or context, not both", details={"change_index": index}
        )

    positions = find_all(text, target.text)
    if target.context is not None:
        positions = _within_context(text, target, positions, index)

    if not positions:
        where = " within the given context" if target.context is not None else ""
        raise TextNotFoundError(
            f"Text not found{where}: {target.text!r}",
            details={"change_index": index, "text": target.text},
        )

    if target.occurrence == "all":
        return positions

    if target.occurrence is None:
        if len(positions) > 1:
            # Don't guess. Tell the client how to disambiguate.
            raise AmbiguousMatchError(
                f"Text appears {len(positions)} times; specify occurrence or context",
                details={
                    "change_index": index,
                    "count": len(positions),
                    "matches": _describe_matches(text, positions, len(target.text)),
                },
            )
        return positions

    if target.occurrence < 1:
        raise InvalidPayloadError(
            "occurrence must be 1 or greater", details={"change_index": index}
        )
    if target.occurrence > len(positions):
        raise TextNotFoundError(
            f"Occurrence {target.occurrence} requested, "
            f"but the text appears {len(positions)} times",
            details={"change_index": index, "text": target.text, "count": len(positions)},
        )
    return [positions[target.occurrence - 1]]


def _within_context(text: str, target: TextTarget, positions: list[int], index: int) -> list[int]:
    """Keep only the matches that sit inside a match of the context."""
    context = target.context
    assert context is not None
    offset = context.find(target.text)
    if offset == -1:
        raise InvalidPayloadError(
            "Context must contain the target text", details={"change_index": index}
        )
    if context.find(target.text, offset + 1) != -1:
        raise InvalidPayloadError(
            "Target text appears more than once in the context", details={"change_index": index}
        )

    candidates = {start + offset for start in find_all_overlapping(text, context)}

    return [p for p in positions if p in candidates]


def _describe_matches(text: str, positions: list[int], length: int) -> list[dict]:
    """Each match with surrounding text that can be sent back as `context`."""
    described = []
    for i, p in enumerate(positions[:MAX_MATCHES_IN_ERROR]):
        lo, hi = snippet_bounds(text, p, p + length, positions, CONTEXT_RADIUS)
        described.append({"occurrence": i + 1, "start": p, "context": text[lo:hi]})
    return described


# ---------- 2. Validate ----------


def _check_overlaps(spans: list[_Span]) -> None:
    """`spans` must be sorted by (start, end)."""
    for prev, curr in pairwise(spans):
        overlaps = curr.start < prev.end
        # Two inserts at the same point have no defined order.
        inserts_at_same_point = curr.start == curr.end == prev.start == prev.end
        if overlaps or inserts_at_same_point:
            raise OverlappingChangesError(
                "Changes overlap",
                details={
                    "change_indexes": [prev.index, curr.index],
                    "ranges": [[prev.start, prev.end], [curr.start, curr.end]],
                },
            )


# ---------- 3. Build ----------


def _build(text: str, spans: list[_Span]) -> ChangeResult:
    """One left-to-right pass: O(len(text) + total replacement length)."""
    pieces: list[str] = []
    applied: list[AppliedChange] = []
    last = 0  # end of the previous span in the original text
    shift = 0  # how far positions have moved in the new text so far

    for span in spans:
        pieces.append(text[last : span.start])
        pieces.append(span.replacement)

        new_start = span.start + shift
        applied.append(
            AppliedChange(
                index=span.index,
                start=span.start,
                end=span.end,
                new_start=new_start,
                new_end=new_start + len(span.replacement),
                old_text=text[span.start : span.end],
                new_text=span.replacement,
            )
        )
        shift += len(span.replacement) - (span.end - span.start)
        last = span.end

    pieces.append(text[last:])
    applied.sort(key=lambda a: (a.index, a.start))  # request order
    return ChangeResult(text="".join(pieces), applied=applied)
