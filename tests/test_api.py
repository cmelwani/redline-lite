from app.main import app
from app.store import get_store


def create(client, text="Hello world", **extra):
    return client.post("/documents", json={"text": text, **extra})


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_create_returns_201_with_etag_and_location(client):
    r = create(client, "MUTUAL NDA\n\nThe parties agree...")
    assert r.status_code == 201
    body = r.json()
    assert body["version"] == 1
    assert body["title"] == "MUTUAL NDA"  # first non-blank line
    assert r.headers["ETag"] == '"1"'
    assert r.headers["Location"] == f"/documents/{body['id']}"


def test_create_uses_given_title(client):
    assert create(client, title="  My NDA ").json()["title"] == "My NDA"


def test_get_returns_document_and_etag(client):
    doc_id = create(client, "abc").json()["id"]
    r = client.get(f"/documents/{doc_id}")
    assert r.status_code == 200
    assert r.json()["text"] == "abc"
    assert r.headers["ETag"] == '"1"'


def test_list_has_summaries_without_text_newest_first(client):
    first = create(client, "one").json()["id"]
    second = create(client, "two!").json()["id"]
    r = client.get("/documents")
    assert [d["id"] for d in r.json()] == [second, first]
    assert "text" not in r.json()[0]
    assert r.json()[0]["length"] == 4


# ---------- Error shape: {error, code, error_code} everywhere ----------


def test_missing_document_is_404(client):
    r = client.get("/documents/doc_999")
    assert r.status_code == 404
    assert r.json() == {
        "error": "Document 'doc_999' not found",
        "code": 404,
        "error_code": "DOCUMENT_NOT_FOUND",
        "details": {"document_id": "doc_999"},
    }


def test_invalid_payload_is_400_and_does_not_echo_input(client):
    r = client.post("/documents", json={"title": "x" * 10_000})
    assert r.status_code == 400
    body = r.json()
    assert body["code"] == 400
    assert body["error_code"] == "INVALID_PAYLOAD"
    assert all("input" not in issue for issue in body["details"]["issues"])


def test_unknown_route_uses_error_shape(client):
    r = client.get("/nope")
    assert r.status_code == 404
    assert r.json()["error_code"] == "ROUTE_NOT_FOUND"


def test_unexpected_error_is_500_without_leaking_details(client):
    class BrokenStore:
        def get(self, doc_id):
            raise RuntimeError("secret internals")

    app.dependency_overrides[get_store] = lambda: BrokenStore()
    r = client.get("/documents/doc_1")
    assert r.status_code == 500
    assert r.json() == {
        "error": "Internal server error",
        "code": 500,
        "error_code": "INTERNAL_ERROR",
    }


def test_index_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
