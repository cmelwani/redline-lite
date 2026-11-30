"""PATCH /documents/{id}: the change engine over HTTP, with If-Match versioning."""

import pytest

TEXT = "The Customer shall pay the Customer fee within 30 days."


@pytest.fixture
def doc_id(client):
    return client.post("/documents", json={"text": TEXT}).json()["id"]


def patch(client, doc_id, changes, if_match='"1"'):
    headers = {"If-Match": if_match} if if_match is not None else {}
    return client.patch(f"/documents/{doc_id}", json={"changes": changes}, headers=headers)


def replace(text, replacement, **target):
    return {"operation": "replace", "target": {"text": text, **target}, "replacement": replacement}


# ---------- Success ----------


def test_patch_returns_new_text_version_and_etag(client, doc_id):
    r = patch(client, doc_id, [replace("30 days", "45 days")])
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "The Customer shall pay the Customer fee within 45 days."
    assert body["version"] == 2
    assert r.headers["ETag"] == '"2"'
    [applied] = body["applied"]
    assert applied["old_text"] == "30 days"
    assert body["text"][applied["new_start"] : applied["new_end"]] == "45 days"


def test_patch_is_saved(client, doc_id):
    patch(client, doc_id, [replace("30 days", "45 days")])
    assert "45 days" in client.get(f"/documents/{doc_id}").json()["text"]


def test_bulk_text_and_range_changes_in_one_request(client, doc_id):
    r = patch(
        client,
        doc_id,
        [
            replace("Customer", "Client", occurrence="all"),
            {"target": {"start": 0, "end": 3}, "replacement": "This"},  # operation defaults
        ],
    )
    assert r.status_code == 200
    assert r.json()["text"] == "This Client shall pay the Client fee within 30 days."


def test_context_disambiguates(client, doc_id):
    r = patch(client, doc_id, [replace("Customer", "Client", context="the Customer fee")])
    assert r.json()["text"] == "The Customer shall pay the Client fee within 30 days."


# ---------- Versioning ----------


def test_missing_if_match_is_428(client, doc_id):
    r = patch(client, doc_id, [replace("30 days", "45 days")], if_match=None)
    assert r.status_code == 428
    assert r.json()["error_code"] == "PRECONDITION_REQUIRED"


@pytest.mark.parametrize("value", ["1", '"abc"', '""', 'W/"1"'])
def test_malformed_if_match_is_400(client, doc_id, value):
    r = patch(client, doc_id, [replace("30 days", "45 days")], if_match=value)
    assert r.status_code == 400


def test_stale_if_match_is_412_and_nothing_changes(client, doc_id):
    assert patch(client, doc_id, [replace("30 days", "45 days")]).status_code == 200
    # A second client still holding version 1:
    r = patch(client, doc_id, [replace("Customer", "Client", occurrence=1)])
    assert r.status_code == 412
    assert r.json()["error_code"] == "VERSION_CONFLICT"
    assert r.json()["details"] == {"current_version": 2, "expected_version": 1}
    assert "Client" not in client.get(f"/documents/{doc_id}").json()["text"]


# ---------- Errors ----------


def test_ambiguous_match_is_422_with_contexts(client, doc_id):
    r = patch(client, doc_id, [replace("Customer", "Client")])
    assert r.status_code == 422
    body = r.json()
    assert body["error_code"] == "AMBIGUOUS_MATCH"
    assert len(body["details"]["matches"]) == 2


def test_failed_batch_saves_nothing(client, doc_id):
    r = patch(client, doc_id, [replace("30 days", "45 days"), replace("Vendor", "Supplier")])
    assert r.status_code == 422
    assert r.json()["details"]["change_index"] == 1
    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["version"] == 1
    assert doc["text"] == TEXT


def test_missing_document_is_404(client):
    r = patch(client, "doc_999", [replace("a", "b")])
    assert r.status_code == 404


@pytest.mark.parametrize(
    "change",
    [
        {"target": {"text": "a"}, "replacment": "b"},  # typo'd field
        {"operation": "delete", "target": {"text": "a"}, "replacement": ""},
        {"target": {"start": -1, "end": 2}, "replacement": "x"},
        {"target": {"text": ""}, "replacement": "x"},
        {"target": {"text": "a", "occurrence": 0}, "replacement": "x"},
    ],
)
def test_malformed_change_is_400(client, doc_id, change):
    r = patch(client, doc_id, [change])
    assert r.status_code == 400
    assert r.json()["error_code"] == "INVALID_PAYLOAD"


def test_empty_changes_is_400(client, doc_id):
    assert patch(client, doc_id, []).status_code == 400
