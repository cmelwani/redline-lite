# Redline Lite

A small document redlining service. Documents change through **tracked changes**:
anyone (a person or an AI agent) proposes edits as suggestions, a reviewer accepts
or rejects them, and every accepted change becomes a new version in the
document's history.

- **Change requests**: replace text by quoting it (with `occurrence` or `context` to
  pick one match) or by character range. 
  - Bulk changes are allowed using an all or nothing model. 
- **Tracked changes**: suggestions stay anchored to the right while other
  edits land, and go `outdated` if someone else rewrites their text.
- **History**: every version records who wrote the change and who accepted it.
- **Optimistic concurrency**: `ETag` / `If-Match` on every write.

Stack: Python 3.12, FastAPI, Pydantic, pytest. Storage is in memory.

## Quick start

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload        # http://localhost:8000, API docs at /docs
pytest -q                           
```

## API

| Method & path | What it does |
|---|---|
| `POST /documents` | Create a document → `201`, `ETag: "1"`, `Location` |
| `GET /documents` | List documents (no text), most recently updated first |
| `GET /documents/{id}` | Get a document → `ETag` = its version |
| `PATCH /documents/{id}` | **Edit in one call**: the author suggests and accepts their own changes → updated text. Humans only. |
| `POST /documents/{id}/suggestions` | **Propose** changes → pending suggestions + `preview`. The document is unchanged. |
| `GET /documents/{id}/suggestions?status=` | List suggestions (`pending` by default; `accepted`, `rejected`, `outdated`, `all`) |
| `POST /documents/{id}/suggestions/{sid}/accept` | Apply a suggestion as a new version → updated text |
| `POST /documents/{id}/suggestions/{sid}/reject` | Close a suggestion without applying it |
| `GET /documents/{id}/history` | Every version: author, author type, who accepted it, exact changes |
| `GET /health` | Liveness check |

Writes that depend on what the client last read (`PATCH`, suggest, accept) require
`If-Match: "<version>"`.

## Errors

Every error has the same shape: `{"error": str, "code": int, "error_code": str, "details"?: {...}}`.
`code` is the HTTP status; `error_code` is a stable reason a client can branch on.

| Status | `error_code` | When |
|---|---|---|
| 400 | `INVALID_PAYLOAD` | Malformed request: bad JSON, unknown field, `occurrence: 0`, no-op change, bad `If-Match` |
| 403 | `AGENT_MUST_SUGGEST` | An agent called `PATCH` |
| 404 | `DOCUMENT_NOT_FOUND`, `SUGGESTION_NOT_FOUND`, `ROUTE_NOT_FOUND` | |
| 409 | `SUGGESTION_NOT_PENDING` | Accepting/rejecting a suggestion that is already resolved or outdated |
| 412 | `VERSION_CONFLICT` | `If-Match` is not the current version |
| 422 | `TEXT_NOT_FOUND`, `AMBIGUOUS_MATCH`, `OVERLAPPING_CHANGES`, `INVALID_RANGE` | Well-formed change that can't be applied |
| 428 | `PRECONDITION_REQUIRED` | Write without `If-Match` |
| 500 | `INTERNAL_ERROR` | Unexpected; details are logged, never returned |

**400 vs 422**: 400 means the request is malformed; 422 means it is well-formed but
doesn't fit this document's text. Validation errors never echo the request body
(a missing field on a 10MB request would otherwise send 10MB back).

## Project layout

```
app/
  core/          pure logic: tokenizer, text helpers, change engine, remap
  api/           HTTP routes: documents (+ PATCH, history), suggestions
  store.py       in-memory state, locking, suggestions, history
  models.py      request/response JSON shapes
  errors.py      error types --> {error, code, error_code, details}
  main.py        app wiring and error handlers
tests/           engine, remap, and API tests (incl. 10MB performance cases)
static/          front end (placeholder)
```
