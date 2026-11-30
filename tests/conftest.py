import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import DocumentStore, get_store


@pytest.fixture
def store() -> DocumentStore:
    return DocumentStore()


@pytest.fixture
def client(store: DocumentStore):
    """A client backed by a fresh, empty store for each test."""
    app.dependency_overrides[get_store] = lambda: store
    # raise_server_exceptions=False: let the 500 handler answer, like in production.
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()
