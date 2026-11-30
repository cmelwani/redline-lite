"""What counts as a word: one rule for documents and queries.

A word is a run of letters and digits (any language). Everything else,
including spaces, punctuation, hyphens and underscores, separates words.
Matching uses a case-folded form; positions always point into the original text.
"""

import re
from collections.abc import Iterator
from typing import NamedTuple

WORD = re.compile(r"[^\W_]+")  # \w minus "_": letters and digits only


class Token(NamedTuple):
    term: str  # normalized form used for matching, e.g. "customer"
    start: int  # character span in the ORIGINAL text: text[start:end]
    end: int


def tokenize(text: str) -> Iterator[Token]:
    """Yield every word in order. A generator, so a 10MB document is never held as tokens."""
    for match in WORD.finditer(text):
        yield Token(match.group().casefold(), match.start(), match.end())


def query_terms(query: str) -> list[str]:
    """The normalized words of a search query, by the same rule as documents."""
    return [token.term for token in tokenize(query)]
