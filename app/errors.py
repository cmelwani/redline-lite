"""Every error the API returns, in one shape: {error, code, error_code, details?}.

`code` is the HTTP status. `error_code` is a stable, machine-readable reason
a client can branch on (two different 422s mean different things).
"""

from typing import Any


class ApiError(Exception):
    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"

    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "error": self.message,
            "code": self.status_code,
            "error_code": self.error_code,
        }
        if self.details is not None:
            body["details"] = self.details
        return body


# ---------- Request / resource ----------


class InvalidPayloadError(ApiError):
    status_code = 400
    error_code = "INVALID_PAYLOAD"


class DocumentNotFoundError(ApiError):
    status_code = 404
    error_code = "DOCUMENT_NOT_FOUND"


class AgentMustSuggestError(ApiError):
    """An agent tried to edit directly; agents may only suggest."""

    status_code = 403
    error_code = "AGENT_MUST_SUGGEST"


# ---------- Concurrency (If-Match / ETag) ----------


class VersionConflictError(ApiError):
    """If-Match names a version that is no longer current."""

    status_code = 412
    error_code = "VERSION_CONFLICT"


class PreconditionRequiredError(ApiError):
    """A write arrived without If-Match, so we can't detect lost updates."""

    status_code = 428
    error_code = "PRECONDITION_REQUIRED"


# ---------- Change engine ----------


class TextNotFoundError(ApiError):
    status_code = 422
    error_code = "TEXT_NOT_FOUND"


class AmbiguousMatchError(ApiError):
    status_code = 422
    error_code = "AMBIGUOUS_MATCH"


class OverlappingChangesError(ApiError):
    status_code = 422
    error_code = "OVERLAPPING_CHANGES"


class InvalidRangeError(ApiError):
    status_code = 422
    error_code = "INVALID_RANGE"


# ---------- Suggestions ----------


class SuggestionNotFoundError(ApiError):
    status_code = 404
    error_code = "SUGGESTION_NOT_FOUND"


class SuggestionNotPendingError(ApiError):
    """Already accepted, rejected, or outdated: it can't be resolved again."""

    status_code = 409
    error_code = "SUGGESTION_NOT_PENDING"


# ---------- AI suggestions ----------


class DocumentTooLargeForAiError(ApiError):
    """Too much text to send to the model at once; select a passage instead."""

    status_code = 422
    error_code = "DOCUMENT_TOO_LARGE_FOR_AI"


class AiSuggestionFailedError(ApiError):
    """The model answered, but not with changes we can use (details.cause says why)."""

    status_code = 502
    error_code = "AI_SUGGESTION_FAILED"


class AiUnavailableError(ApiError):
    """The AI isn't set up here (no SDK or no credentials)."""

    status_code = 503
    error_code = "AI_UNAVAILABLE"
