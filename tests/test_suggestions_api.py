"""Suggest -> accept/reject -> history, over HTTP."""

import pytest

TEXT = "The Customer shall pay the Customer fee within 30 days."


@pytest.fixture
def doc_id(client):
    return client.post("/documents", json={"text": TEXT, "author": "alice"}).json()["id"]


def suggest(client, doc_id, changes, if_match='"1"', **extra):
    headers = {"If-Match": if_match} if if_match is not None else {}
    body = {"changes": changes, "author": "bob", **extra}
    return client.post(f"/documents/{doc_id}/suggestions", json=body, headers=headers)


def replace(text, replacement, **target):
    return {"operation": "replace", "target": {"text": text, **target}, "replacement": replacement}


def accept(client, doc_id, sid, reviewer="alice", if_match=None):
    """Accept as a reviewer looking at the latest version, unless if_match says otherwise."""
    if if_match is None:
        if_match = client.get(f"/documents/{doc_id}").headers["ETag"]
    return client.post(
        f"/documents/{doc_id}/suggestions/{sid}/accept",
        json={"reviewer": reviewer},
        headers={"If-Match": if_match},
    )


def reject(client, doc_id, sid, reviewer="alice"):
    return client.post(f"/documents/{doc_id}/suggestions/{sid}/reject", json={"reviewer": reviewer})


def text_of(client, doc_id):
    return client.get(f"/documents/{doc_id}").json()["text"]


# ---------- Suggest: nothing changes yet ----------


def test_suggest_returns_preview_and_leaves_document_untouched(client, doc_id):
    r = suggest(client, doc_id, [replace("30 days", "45 days")])
    assert r.status_code == 201
    body = r.json()
    assert body["preview"] == "The Customer shall pay the Customer fee within 45 days."
    [s] = body["suggestions"]
    assert s["status"] == "pending"
    assert s["spans"] == [{"start": 47, "end": 54, "old_text": "30 days"}]
    assert s["author"] == "bob"
    assert s["author_type"] == "human"
    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["text"] == TEXT
    assert doc["version"] == 1


def test_agent_suggestions_are_also_only_suggestions(client, doc_id):
    r = suggest(client, doc_id, [replace("30 days", "45 days")], author_type="agent")
    assert r.json()["suggestions"][0]["author_type"] == "agent"
    assert text_of(client, doc_id) == TEXT


def test_each_change_is_one_suggestion_and_all_matches_stay_together(client, doc_id):
    r = suggest(
        client,
        doc_id,
        [
            replace("Customer", "Client", occurrence="all"),
            {"target": {"start": 0, "end": 3}, "replacement": "This"},
        ],
    )
    first, second = r.json()["suggestions"]
    assert len(first["spans"]) == 2
    assert len(second["spans"]) == 1
    assert r.json()["preview"] == "This Client shall pay the Client fee within 30 days."


def test_list_shows_pending_by_default(client, doc_id):
    suggest(client, doc_id, [replace("30 days", "45 days")])
    r = client.get(f"/documents/{doc_id}/suggestions")
    assert [s["status"] for s in r.json()] == ["pending"]


# ---------- Accept ----------


def test_accept_applies_new_version_and_returns_text(client, doc_id):
    sid = suggest(client, doc_id, [replace("30 days", "45 days")]).json()["suggestions"][0]["id"]
    r = accept(client, doc_id, sid)
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "The Customer shall pay the Customer fee within 45 days."
    assert body["version"] == 2
    assert r.headers["ETag"] == '"2"'
    assert body["suggestion"]["status"] == "accepted"
    assert body["suggestion"]["resolved_by"] == "alice"
    [a] = body["applied"]
    assert body["text"][a["new_start"] : a["new_end"]] == "45 days"


def test_accepting_one_keeps_other_pending_suggestions_aligned(client, doc_id):
    first, second = suggest(
        client,
        doc_id,
        [replace("The", "This"), replace("30 days", "forty-five (45) days")],
    ).json()["suggestions"]
    accept(client, doc_id, first["id"])  # +1 char before the second suggestion
    [pending] = client.get(f"/documents/{doc_id}/suggestions").json()
    [span] = pending["spans"]
    assert text_of(client, doc_id)[span["start"] : span["end"]] == "30 days"
    r = accept(client, doc_id, second["id"])
    assert (
        r.json()["text"] == "This Customer shall pay the Customer fee within forty-five (45) days."
    )


def test_overlapping_suggestion_becomes_outdated_when_other_is_accepted(client, doc_id):
    a = suggest(client, doc_id, [replace("30 days", "45 days")]).json()["suggestions"][0]
    b = suggest(client, doc_id, [replace("within 30", "in 60")]).json()["suggestions"][0]
    accept(client, doc_id, a["id"])
    outdated = client.get(f"/documents/{doc_id}/suggestions?status=outdated").json()
    assert [s["id"] for s in outdated] == [b["id"]]
    r = accept(client, doc_id, b["id"])
    assert r.status_code == 409
    assert r.json()["error_code"] == "SUGGESTION_NOT_PENDING"


def test_accept_twice_is_409(client, doc_id):
    sid = suggest(client, doc_id, [replace("30 days", "45 days")]).json()["suggestions"][0]["id"]
    accept(client, doc_id, sid)
    assert accept(client, doc_id, sid).status_code == 409


def test_unknown_suggestion_is_404(client, doc_id):
    r = accept(client, doc_id, "sug_999")
    assert r.status_code == 404
    assert r.json()["error_code"] == "SUGGESTION_NOT_FOUND"


def test_accept_without_if_match_is_428(client, doc_id):
    sid = suggest(client, doc_id, [replace("30 days", "45 days")]).json()["suggestions"][0]["id"]
    r = client.post(f"/documents/{doc_id}/suggestions/{sid}/accept", json={"reviewer": "alice"})
    assert r.status_code == 428


def test_accept_from_a_stale_view_is_412(client, doc_id):
    """The reviewer saw version 1; someone else's accept made it version 2."""
    first, second = suggest(
        client, doc_id, [replace("shall pay", "shall not be required to pay"), replace("30", "45")]
    ).json()["suggestions"]
    assert accept(client, doc_id, first["id"], if_match='"1"').status_code == 200
    r = accept(client, doc_id, second["id"], if_match='"1"')  # still looking at v1
    assert r.status_code == 412
    assert r.json()["error_code"] == "VERSION_CONFLICT"
    # Still pending: after refreshing, the reviewer can decide again.
    assert accept(client, doc_id, second["id"], if_match='"2"').status_code == 200


# ---------- Reject ----------


def test_reject_leaves_text_and_version(client, doc_id):
    sid = suggest(client, doc_id, [replace("30 days", "45 days")]).json()["suggestions"][0]["id"]
    r = reject(client, doc_id, sid)
    assert r.json()["status"] == "rejected"
    assert r.json()["resolved_by"] == "alice"
    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["text"], doc["version"]) == (TEXT, 1)
    assert client.get(f"/documents/{doc_id}/suggestions").json() == []


# ---------- History ----------


def test_history_records_who_suggested_and_who_accepted(client, doc_id):
    sid = suggest(client, doc_id, [replace("30 days", "45 days")], author_type="agent").json()[
        "suggestions"
    ][0]["id"]
    accept(client, doc_id, sid, reviewer="carol")
    versions = client.get(f"/documents/{doc_id}/history").json()["versions"]
    assert [v["version"] for v in versions] == [1, 2]
    assert versions[0]["author"] == "alice"
    assert versions[0]["changes"] == []
    v2 = versions[1]
    assert (v2["author"], v2["author_type"], v2["accepted_by"]) == ("bob", "agent", "carol")
    assert v2["suggestion_ids"] == [sid]
    assert v2["changes"][0]["old_text"] == "30 days"
    assert v2["changes"][0]["new_text"] == "45 days"


def test_rejected_suggestions_are_not_in_history(client, doc_id):
    sid = suggest(client, doc_id, [replace("30 days", "45 days")]).json()["suggestions"][0]["id"]
    reject(client, doc_id, sid)
    assert len(client.get(f"/documents/{doc_id}/history").json()["versions"]) == 1


# ---------- Versioning ----------


def test_missing_if_match_is_428(client, doc_id):
    r = suggest(client, doc_id, [replace("30 days", "45 days")], if_match=None)
    assert r.status_code == 428
    assert r.json()["error_code"] == "PRECONDITION_REQUIRED"


@pytest.mark.parametrize("value", ["1", '"abc"', '""', 'W/"1"'])
def test_malformed_if_match_is_400(client, doc_id, value):
    assert (
        suggest(client, doc_id, [replace("30 days", "45 days")], if_match=value).status_code == 400
    )


def test_suggesting_on_a_stale_version_is_412(client, doc_id):
    sid = suggest(client, doc_id, [replace("30 days", "45 days")]).json()["suggestions"][0]["id"]
    accept(client, doc_id, sid)
    # A client still holding version 1 quotes text that may have moved:
    r = suggest(client, doc_id, [replace("Customer", "Client", occurrence=1)])
    assert r.status_code == 412
    assert r.json()["error_code"] == "VERSION_CONFLICT"
    assert r.json()["details"] == {"current_version": 2, "expected_version": 1}


# ---------- Validation: all or nothing ----------


def test_ambiguous_match_is_422_with_contexts(client, doc_id):
    r = suggest(client, doc_id, [replace("Customer", "Client")])
    assert r.status_code == 422
    assert r.json()["error_code"] == "AMBIGUOUS_MATCH"
    assert len(r.json()["details"]["matches"]) == 2


def test_one_bad_change_saves_no_suggestions(client, doc_id):
    r = suggest(client, doc_id, [replace("30 days", "45 days"), replace("Vendor", "Supplier")])
    assert r.status_code == 422
    assert r.json()["details"]["change_index"] == 1
    assert client.get(f"/documents/{doc_id}/suggestions?status=all").json() == []


def test_no_op_change_is_400(client, doc_id):
    r = suggest(client, doc_id, [replace("30 days", "30 days")])
    assert r.status_code == 400


def test_missing_document_is_404(client):
    assert suggest(client, "doc_999", [replace("a", "b")]).status_code == 404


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
    r = suggest(client, doc_id, [change])
    assert r.status_code == 400
    assert r.json()["error_code"] == "INVALID_PAYLOAD"


def test_author_is_required(client, doc_id):
    r = client.post(
        f"/documents/{doc_id}/suggestions",
        json={"changes": [replace("30 days", "45 days")]},
        headers={"If-Match": '"1"'},
    )
    assert r.status_code == 400


def test_author_type_must_be_human_or_agent(client, doc_id):
    r = suggest(client, doc_id, [replace("30 days", "45 days")], author_type="robot")
    assert r.status_code == 400
