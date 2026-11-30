import pytest
from fastapi.testclient import TestClient

from app.ai import ProposedChange, Selection, get_suggester
from app.main import app
from app.store import DocumentStore, get_store


class FakeSuggester:
    """Stands in for Claude: returns canned changes and records each call."""

    def __init__(self) -> None:
        self.changes: list[ProposedChange] = []
        self.error: Exception | None = None
        self.calls: list[tuple[str, str, Selection | None]] = []

    def returns(self, *changes: dict) -> None:
        self.changes = [
            ProposedChange(
                text=c["text"],
                context=c.get("context") or None,
                replacement=c["replacement"],
                rationale=c.get("rationale", "Because."),
            )
            for c in changes
        ]

    def propose(self, document, instruction, selection):
        self.calls.append((document, instruction, selection))
        if self.error is not None:
            raise self.error
        return self.changes


@pytest.fixture
def store() -> DocumentStore:
    return DocumentStore()


@pytest.fixture
def suggester() -> FakeSuggester:
    return FakeSuggester()


@pytest.fixture
def client(store: DocumentStore, suggester: FakeSuggester):
    """A client backed by a fresh, empty store and a fake AI for each test.

    Tests never call the real Claude API.
    """
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_suggester] = lambda: suggester
    # raise_server_exceptions=False: let the 500 handler answer, like in production.
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()
