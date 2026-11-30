"""PATCH /documents/{id}: suggest + self-accept in one call (not a backdoor)."""

import pytest

TEXT = "The Customer shall pay the Customer fee within 30 days."


@pytest.fixture
def doc_id(client):
    return client.post("/documents", json={"text": TEXT, "author": "alice"}).json()["id"]


def edit(client, doc_id, changes, if_match='"1"', **extra):
    headers = {"If-Match": if_match} if if_match is not None else {}
    body = {"changes": changes, "author": "alice", **extra}
    return client.patch(f"/documents/{doc_id}", json=body, headers=headers)


def replace(text, replacement, **target):
    return {"operation": "replace", "target": {"text": text, **target}, "replacement": replacement}


def test_edit_returns_updated_text_version_and_etag(client, doc_id):
    r = edit(client, doc_id, [replace("30 days", "45 days")])
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "The Customer shall pay the Customer fee within 45 days."
    assert body["version"] == 2
    assert r.headers["ETag"] == '"2"'
    [s] = body["suggestions"]
    assert (s["status"], s["author"], s["resolved_by"]) == ("accepted", "alice", "alice")
    [a] = body["applied"]
    assert body["text"][a["new_start"] : a["new_end"]] == "45 days"


def test_bulk_edit_is_one_version(client, doc_id):
    r = edit(
        client,
        doc_id,
        [
            replace("Customer", "Client", occurrence="all"),
            {"target": {"start": 0, "end": 3}, "replacement": "This"},
        ],
    )
    body = r.json()
    assert body["text"] == "This Client shall pay the Client fee within 30 days."
    assert body["version"] == 2
    assert len(body["suggestions"]) == 2
    assert sorted(a["index"] for a in body["applied"]) == [0, 0, 1]


def test_edit_is_recorded_in_history_like_any_accept(client, doc_id):
    sids = [
        s["id"] for s in edit(client, doc_id, [replace("30 days", "45 days")]).json()["suggestions"]
    ]
    v2 = client.get(f"/documents/{doc_id}/history").json()["versions"][1]
    assert (v2["author"], v2["accepted_by"]) == ("alice", "alice")
    assert v2["suggestion_ids"] == sids
    assert v2["changes"][0]["old_text"] == "30 days"


def test_agents_cannot_edit_directly(client, doc_id):
    r = edit(client, doc_id, [replace("30 days", "45 days")], author_type="agent")
    assert r.status_code == 403
    assert r.json()["error_code"] == "AGENT_MUST_SUGGEST"
    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["text"], doc["version"]) == (TEXT, 1)
    assert client.get(f"/documents/{doc_id}/suggestions?status=all").json() == []


def test_edit_keeps_pending_suggestions_aligned(client, doc_id):
    pending = client.post(
        f"/documents/{doc_id}/suggestions",
        json={"changes": [replace("30 days", "60 days")], "author": "bob"},
        headers={"If-Match": '"1"'},
    ).json()["suggestions"][0]
    edit(client, doc_id, [replace("The", "This")])
    [moved] = client.get(f"/documents/{doc_id}/suggestions").json()
    assert moved["id"] == pending["id"]
    [span] = moved["spans"]
    text = client.get(f"/documents/{doc_id}").json()["text"]
    assert text[span["start"] : span["end"]] == "30 days"


def test_edit_outdates_overlapping_pending_suggestion(client, doc_id):
    client.post(
        f"/documents/{doc_id}/suggestions",
        json={"changes": [replace("30 days", "60 days")], "author": "bob"},
        headers={"If-Match": '"1"'},
    )
    edit(client, doc_id, [replace("within 30", "in 45")])
    assert len(client.get(f"/documents/{doc_id}/suggestions?status=outdated").json()) == 1


def test_missing_if_match_is_428(client, doc_id):
    r = edit(client, doc_id, [replace("30 days", "45 days")], if_match=None)
    assert r.status_code == 428


def test_stale_if_match_is_412_and_nothing_changes(client, doc_id):
    assert edit(client, doc_id, [replace("30 days", "45 days")]).status_code == 200
    r = edit(client, doc_id, [replace("Customer", "Client", occurrence=1)])
    assert r.status_code == 412
    assert r.json()["details"] == {"current_version": 2, "expected_version": 1}
    assert "Client" not in client.get(f"/documents/{doc_id}").json()["text"]


def test_failed_edit_saves_nothing(client, doc_id):
    r = edit(client, doc_id, [replace("30 days", "45 days"), replace("Vendor", "Supplier")])
    assert r.status_code == 422
    assert r.json()["details"]["change_index"] == 1
    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["text"], doc["version"]) == (TEXT, 1)
    assert client.get(f"/documents/{doc_id}/suggestions?status=all").json() == []
