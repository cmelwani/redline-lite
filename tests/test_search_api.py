"""GET /documents/search and GET /documents/{id}/search over HTTP."""


def create_doc(client, text: str) -> dict:
    return client.post("/documents", json={"text": text}).json()


def search(client, **params):
    return client.get("/documents/search", params=params)


def search_doc(client, doc_id, **params):
    return client.get(f"/documents/{doc_id}/search", params=params)


def edit(client, doc_id, changes, version):
    return client.patch(
        f"/documents/{doc_id}",
        json={"author": "alice", "changes": changes},
        headers={"If-Match": f'"{version}"'},
    )


# ---------- Searching ----------


def test_search_across_all_documents_most_matches_first(client):
    a = create_doc(client, "The vendor shall pay.")
    b = create_doc(client, "vendor and vendor again.")
    r = search(client, q="vendor")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3
    assert [h["document_id"] for h in body["hits"]] == [b["id"], b["id"], a["id"]]


def test_search_route_is_not_mistaken_for_a_document_id(client):
    create_doc(client, "anything")
    assert search(client, q="anything").json()["total"] == 1  # not a 404 for doc "search"


def test_hit_fields_are_exact(client):
    doc = create_doc(client, "The Customer shall pay the customer fee.")
    first = search_doc(client, doc["id"], q="CUSTOMER").json()["hits"][0]
    assert first == {
        "document_id": doc["id"],
        "version": 1,
        "matched_text": "Customer",
        "start": 4,
        "end": 12,
        "occurrence": 1,
        "snippet": "The Customer shall pay the customer fee.",  # "customer" isn't an exact repeat
        "snippet_start": 0,
    }


def test_document_ids_limit_the_scope(client):
    a = create_doc(client, "fee.")
    create_doc(client, "fee.")
    c = create_doc(client, "fee.")
    r = search(client, q="fee", document_ids=f"{a['id']}, {c['id']},{a['id']}")  # spaces + repeat
    assert {h["document_id"] for h in r.json()["hits"]} == {a["id"], c["id"]}


def test_unknown_document_ids_are_404(client):
    doc = create_doc(client, "text")
    r = search(client, q="text", document_ids=f"{doc['id']},doc_missing")
    assert r.status_code == 404
    assert r.json()["error_code"] == "DOCUMENT_NOT_FOUND"
    assert r.json()["details"] == {"document_ids": ["doc_missing"]}


def test_single_document_search_on_unknown_document_is_404(client):
    assert search_doc(client, "doc_missing", q="x").status_code == 404


def test_pagination(client):
    doc = create_doc(client, " ".join(["fee"] * 5))
    body = search_doc(client, doc["id"], q="fee", limit=2, offset=3).json()
    assert (body["total"], body["limit"], body["offset"]) == (5, 2, 3)
    assert len(body["hits"]) == 2


# ---------- The index follows the document's CURRENT text ----------


def test_search_reflects_accepted_changes(client):
    doc = create_doc(client, "The Customer shall pay the Customer fee.")
    changes = [{"target": {"text": "Customer", "occurrence": "all"}, "replacement": "Client"}]
    assert edit(client, doc["id"], changes, version=1).status_code == 200
    assert search_doc(client, doc["id"], q="customer").json()["total"] == 0
    hits = search_doc(client, doc["id"], q="client").json()["hits"]
    assert len(hits) == 2 and all(h["version"] == 2 for h in hits)


def test_pending_suggestions_do_not_change_search(client):
    doc = create_doc(client, "The Customer shall pay.")
    client.post(
        f"/documents/{doc['id']}/suggestions",
        json={"author": "bob", "changes": [{"target": {"text": "Customer"}, "replacement": "X"}]},
        headers={"If-Match": '"1"'},
    )
    assert search_doc(client, doc["id"], q="customer").json()["total"] == 1
    assert search_doc(client, doc["id"], q="x").json()["total"] == 0


def test_failed_change_leaves_search_unchanged(client):
    doc = create_doc(client, "The Customer shall pay the Customer fee.")
    ambiguous = [{"target": {"text": "Customer"}, "replacement": "Client"}]
    assert edit(client, doc["id"], ambiguous, version=1).status_code == 422
    body = search_doc(client, doc["id"], q="customer").json()
    assert body["total"] == 2 and body["hits"][0]["version"] == 1


def test_search_then_edit_round_trip(client):
    """A hit's matched_text + occurrence + version work directly as an edit."""
    doc = create_doc(client, "Fees are due within 30 days. Notice takes 30 days.")
    hit = search_doc(client, doc["id"], q="30 days").json()["hits"][1]
    target = {"text": hit["matched_text"], "occurrence": hit["occurrence"]}
    r = edit(client, doc["id"], [{"target": target, "replacement": "60 days"}], hit["version"])
    assert r.status_code == 200
    assert r.json()["text"] == "Fees are due within 30 days. Notice takes 60 days."


# ---------- Validation (400) ----------


def assert_invalid(r):
    assert r.status_code == 400, r.json()
    assert r.json()["error_code"] == "INVALID_PAYLOAD"


def test_missing_query_is_invalid(client):
    assert_invalid(client.get("/documents/search"))


def test_query_without_words_is_invalid(client):
    assert_invalid(search(client, q="  !!! "))


def test_limit_and_offset_bounds(client):
    assert_invalid(search(client, q="x", limit=0))
    assert_invalid(search(client, q="x", limit=101))
    assert_invalid(search(client, q="x", offset=-1))
    assert_invalid(search(client, q="x", limit="ten"))
