"""The Claude suggester itself, with a fake Anthropic client (no network)."""

import json
from types import SimpleNamespace

import pytest

from app.ai import MODEL, OUTPUT_SCHEMA, ClaudeSuggester, build_prompt, parse_changes
from app.errors import AiSuggestionFailedError, AiUnavailableError


class FakeMessages:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.kwargs = response, error, None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if self.error is not None:
            raise self.error
        return self.response


def fake_client(messages: FakeMessages):
    return SimpleNamespace(beta=SimpleNamespace(messages=messages))


def response(text="", stop_reason="end_turn", category=None):
    return SimpleNamespace(
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category=category),
        content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)],
    )


CHANGES = {
    "changes": [
        {"text": "30 days", "context": "", "replacement": "45 days", "rationale": "Longer."}
    ]
}


def test_parses_structured_output():
    messages = FakeMessages(response(json.dumps(CHANGES)))
    [change] = ClaudeSuggester(fake_client(messages)).propose("Pay in 30 days.", "extend", None)
    assert (change.text, change.context, change.replacement) == ("30 days", None, "45 days")


def test_request_shape():
    messages = FakeMessages(response(json.dumps(CHANGES)))
    ClaudeSuggester(fake_client(messages)).propose("Pay in 30 days.", "extend", None)
    kw = messages.kwargs
    assert kw["model"] == MODEL
    assert kw["output_config"]["format"] == {"type": "json_schema", "schema": OUTPUT_SCHEMA}
    assert kw["fallbacks"] == "default"
    assert "Pay in 30 days." in kw["messages"][0]["content"]


def test_refusal_is_502():
    messages = FakeMessages(response(stop_reason="refusal", category="cyber"))
    with pytest.raises(AiSuggestionFailedError) as exc:
        ClaudeSuggester(fake_client(messages)).propose("x", "y", None)
    assert exc.value.details == {"cause": "REFUSAL", "category": "cyber"}


def test_truncated_answer_is_502():
    messages = FakeMessages(response(stop_reason="max_tokens"))
    with pytest.raises(AiSuggestionFailedError) as exc:
        ClaudeSuggester(fake_client(messages)).propose("x", "y", None)
    assert exc.value.details["cause"] == "TRUNCATED"


def test_missing_credentials_is_unavailable():
    messages = FakeMessages(error=TypeError("Could not resolve authentication method"))
    with pytest.raises(AiUnavailableError):
        ClaudeSuggester(fake_client(messages)).propose("x", "y", None)


@pytest.mark.parametrize("raw", ["not json", "{}", '{"changes": [{"text": "a"}]}'])
def test_malformed_output_is_502(raw):
    with pytest.raises(AiSuggestionFailedError) as exc:
        parse_changes(raw)
    assert exc.value.details["cause"] == "INVALID_OUTPUT"


def test_prompt_with_selection_marks_it_and_limits_context():
    doc = "A" * 5000 + "SELECTED" + "B" * 5000
    prompt = build_prompt(doc, "fix it", (5000, 5008))
    assert "<selection>\nSELECTED\n</selection>" in prompt
    assert "Only change text inside <selection>" in prompt
    assert len(prompt) < 5000  # surrounding context is capped, not the whole document
