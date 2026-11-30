"""POST /documents/{id}/suggestions/ai with a fake model: the AI can only suggest."""

import pytest

from app.ai import MAX_DOCUMENT_CHARS
from app.errors import AiUnavailableError

TEXT = (
    "3.3 The Receiving Party shall notify the Disclosing Party within five (5) business days.\n"
    "5. Within thirty (30) days after a written request, the Receiving Party shall return "
    "all materials. Notice of termination takes thirty (30) days."
)


@pytest.fixture
def doc_id(client):
    return client.post("/documents", json={"text": TEXT}).json()["id"]


def ask(client, doc_id, instruction="Tighten the deadlines", if_match='"1"', **extra):
    headers = {"If-Match": if_match} if if_match is not None else {}
    body = {"instruction": instruction, **extra}
    return client.post(f"/documents/{doc_id}/suggestions/ai", json=body, headers=headers)


def text_of(client, doc_id):
    return client.get(f"/documents/{doc_id}").json()["text"]


# ---------- The AI suggests; nothing is applied ----------


def test_ai_changes_become_pending_agent_suggestions(client, doc_id, suggester):
    suggester.returns(
        {
            "text": "within five (5) business days",
            "replacement": "within forty-eight (48) hours",
            "rationale": "Faster notice limits exposure.",
        }
    )
    r = ask(client, doc_id)
    assert r.status_code == 201
    [s] = r.json()["suggestions"]
    assert (s["author"], s["author_type"], s["status"]) == ("claude", "agent", "pending")
    assert s["note"] == "Faster notice limits exposure."
    assert s["spans"][0]["old_text"] == "within five (5) business days"
    assert "forty-eight (48) hours" in r.json()["preview"]
    assert text_of(client, doc_id) == TEXT  # untouched
    assert client.get(f"/documents/{doc_id}").json()["version"] == 1


def test_each_change_keeps_its_own_rationale(client, doc_id, suggester):
    suggester.returns(
        {"text": "five (5) business days", "replacement": "two (2) days", "rationale": "A"},
        {
            "text": "thirty (30) days",
            "context": "Within thirty (30) days after",
            "replacement": "ten (10) days",
            "rationale": "B",
        },
    )
    notes = [s["note"] for s in ask(client, doc_id).json()["suggestions"]]
    assert notes == ["A", "B"]


def test_accepted_ai_suggestion_is_credited_to_the_agent_in_history(client, doc_id, suggester):
    suggester.returns({"text": "five (5) business days", "replacement": "two (2) days"})
    sid = ask(client, doc_id).json()["suggestions"][0]["id"]
    client.post(
        f"/documents/{doc_id}/suggestions/{sid}/accept",
        json={"reviewer": "alice"},
        headers={"If-Match": '"1"'},
    )
    v2 = client.get(f"/documents/{doc_id}/history").json()["versions"][1]
    assert (v2["author"], v2["author_type"], v2["accepted_by"]) == ("claude", "agent", "alice")


def test_no_changes_is_200_with_unchanged_preview(client, doc_id, suggester):
    suggester.returns()
    r = ask(client, doc_id)
    assert r.status_code == 200
    assert r.json() == {"suggestions": [], "preview": TEXT}


def test_instruction_and_document_reach_the_model(client, doc_id, suggester):
    ask(client, doc_id, instruction="Favor the Disclosing Party")
    [(document, instruction, selection)] = suggester.calls
    assert (document, instruction, selection) == (TEXT, "Favor the Disclosing Party", None)


# ---------- Bad model output is caught by the engine; nothing saved ----------


@pytest.mark.parametrize(
    "change, cause",
    [
        ({"text": "thirty (30) days", "replacement": "ten (10) days"}, "AMBIGUOUS_MATCH"),
        ({"text": "sixty (60) days", "replacement": "ten (10) days"}, "TEXT_NOT_FOUND"),
        (
            {"text": "five (5) business days", "replacement": "five (5) business days"},
            "INVALID_PAYLOAD",
        ),
    ],
)
def test_unusable_ai_output_is_502_and_saves_nothing(client, doc_id, suggester, change, cause):
    suggester.returns(
        {"text": "Receiving Party shall notify", "replacement": "Recipient shall notify"}, change
    )
    r = ask(client, doc_id)
    assert r.status_code == 502
    body = r.json()
    assert body["error_code"] == "AI_SUGGESTION_FAILED"
    assert body["details"]["cause"] == cause
    assert client.get(f"/documents/{doc_id}/suggestions?status=all").json() == []


def test_overlapping_ai_changes_are_rejected(client, doc_id, suggester):
    suggester.returns(
        {"text": "five (5) business days", "replacement": "two (2) days"},
        {"text": "(5) business", "replacement": "(2) calendar"},
    )
    r = ask(client, doc_id)
    assert r.status_code == 502
    assert r.json()["details"]["cause"] == "OVERLAPPING_CHANGES"


def test_ai_unavailable_is_503(client, doc_id, suggester):
    suggester.error = AiUnavailableError("Claude API credentials aren't configured")
    r = ask(client, doc_id)
    assert r.status_code == 503
    assert r.json()["error_code"] == "AI_UNAVAILABLE"


# ---------- Selection: the AI can only edit inside it ----------


def selection_of(text: str) -> dict:
    start = TEXT.index(text)
    return {"start": start, "end": start + len(text)}


def test_quote_is_resolved_inside_the_selection(client, doc_id, suggester):
    """ "thirty (30) days" appears twice in the document but once in the selection."""
    section_5 = TEXT[TEXT.index("5. Within") : TEXT.index(" Notice of termination")]
    suggester.returns({"text": "thirty (30) days", "replacement": "ten (10) days"})
    r = ask(client, doc_id, selection=selection_of(section_5))
    assert r.status_code == 201
    [span] = r.json()["suggestions"][0]["spans"]
    assert span["start"] == TEXT.index("thirty (30) days")  # the first one, in section 5
    assert "Within ten (10) days" in r.json()["preview"]
    assert r.json()["preview"].endswith("takes thirty (30) days.")


def test_quote_outside_the_selection_is_rejected(client, doc_id, suggester):
    suggester.returns({"text": "five (5) business days", "replacement": "two (2) days"})
    r = ask(client, doc_id, selection=selection_of("Notice of termination takes thirty (30) days."))
    assert r.status_code == 502
    assert r.json()["details"]["cause"] == "TEXT_NOT_FOUND"


def test_selection_is_passed_to_the_model(client, doc_id, suggester):
    sel = selection_of("Notice of termination")
    ask(client, doc_id, selection=sel)
    assert suggester.calls[0][2] == (sel["start"], sel["end"])


@pytest.mark.parametrize(
    "sel", [{"start": 5, "end": 5}, {"start": 9, "end": 4}, {"start": 0, "end": 10_000}]
)
def test_bad_selection_is_422_and_model_not_called(client, doc_id, suggester, sel):
    r = ask(client, doc_id, selection=sel)
    assert r.status_code == 422
    assert r.json()["error_code"] == "INVALID_RANGE"
    assert suggester.calls == []


# ---------- Checked before paying for a model call ----------


def test_stale_if_match_is_412_and_model_not_called(client, doc_id, suggester):
    r = ask(client, doc_id, if_match='"7"')
    assert r.status_code == 412
    assert suggester.calls == []


def test_missing_if_match_is_428(client, doc_id, suggester):
    assert ask(client, doc_id, if_match=None).status_code == 428
    assert suggester.calls == []


def test_missing_document_is_404(client, suggester):
    assert ask(client, "doc_999").status_code == 404


def test_huge_document_needs_a_selection(client, suggester):
    big = client.post("/documents", json={"text": "x " * MAX_DOCUMENT_CHARS}).json()["id"]
    r = ask(client, big)
    assert r.status_code == 422
    assert r.json()["error_code"] == "DOCUMENT_TOO_LARGE_FOR_AI"
    assert suggester.calls == []
    assert ask(client, big, selection={"start": 0, "end": 100}).status_code == 200


@pytest.mark.parametrize("body", [{}, {"instruction": ""}, {"instruction": "x", "extra": 1}])
def test_malformed_request_is_400(client, doc_id, body):
    r = client.post(f"/documents/{doc_id}/suggestions/ai", json=body, headers={"If-Match": '"1"'})
    assert r.status_code == 400
