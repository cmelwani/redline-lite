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
| `POST /documents/{id}/suggestions/ai` | **Ask Claude** for redlines `{instruction, selection?}` → pending agent suggestions + `preview` |
| `GET /health` | Liveness check |

Writes that depend on what the client last read (`PATCH`, suggest, accept, AI suggest)
require `If-Match: "<version>"`.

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
| 422 | `DOCUMENT_TOO_LARGE_FOR_AI` | AI request on a document over 200k characters without a `selection` |
| 428 | `PRECONDITION_REQUIRED` | Write without `If-Match` |
| 500 | `INTERNAL_ERROR` | Unexpected; details are logged, never returned |
| 502 | `AI_SUGGESTION_FAILED` | The model's answer couldn't be used; `details.cause` says why (e.g. `AMBIGUOUS_MATCH`, `REFUSAL`) |
| 503 | `AI_UNAVAILABLE` | No Anthropic SDK or credentials configured |

**400 vs 422**: 400 means the request is malformed; 422 means it is well-formed but
doesn't fit this document's text. Validation errors never echo the request body
(a missing field on a 10MB request would otherwise send 10MB back).

## AI suggestions

`POST /documents/{id}/suggestions/ai` asks Claude (`claude-opus-5-5`) to propose
redlines. The AI gets no special powers: it is one more author whose suggestions
a person must accept.

- **Same change format as people.** Structured outputs make the model return
  `{text, context, replacement, rationale}`: quoted text, not character offsets,
  which models are bad at. The change engine validates every quote, so a misquote
  is `TEXT_NOT_FOUND` / `AMBIGUOUS_MATCH`, never an edit in the wrong place.
- **All or nothing.** If any proposed change can't be applied, nothing is saved and
  the endpoint returns `502 AI_SUGGESTION_FAILED` with the engine's reason. It's 502,
  not 422, because the client's request was fine; the upstream answer wasn't.
- **Selection is enforced, not requested.** With a `selection`, the model's quotes
  are resolved by running the engine on the selected text only, so it cannot edit
  outside it. The model sees the selection plus 2,000 characters on each side.
- **Cheap checks first.** `If-Match`, the selection, and the size cap are checked
  before calling the model, so stale or invalid requests cost nothing.
- **Untrusted input.** The prompt treats the document as data, not instructions;
  refusals, truncation and malformed output become clean 502s; a declined request
  is retried on Anthropic's recommended fallback model (`fallbacks: "default"`).
- **Testable without the API.** The model sits behind a `Suggester` interface
  injected with FastAPI `Depends`; tests use a fake, so they need no key or network.

### Prompt evaluation

`scripts/eval_ai_prompts.py` compares system prompts on five tasks from
`samples/contracts` (NDA and employment letter whole; MSA §3, SaaS §5 and lease §4
as selections), each asking for edits in one party's favor. Answers are scored with
the change engine, so the metrics are objective. One run per prompt and task,
15 live calls, about $0.75:

| Prompt | Usable answers | Valid changes | Changes per task | Avg quote (chars) | Avg latency | Avg cost |
|---|---|---|---|---|---|---|
| **A baseline** (shipped) | 5/5 | 48/48 | 9.6 | 49 | 14.8s | $0.043 |
| B drafting conventions + example | 5/5 | 52/52 | 10.4 | 33 | 19.2s | $0.054 |
| C minimal (4 lines) | 5/5 | 34/34 | 6.8 | 110 | 17.4s | $0.050 |

- **Correctness didn't depend on the prompt.** Every answer applied cleanly under
  all three, including the minimal one: structured outputs and engine validation
  guarantee it, not the prompt.
- **Reviewability did.** B's quoted spans were about a third shorter than A's in
  all five tasks (e.g. `"cumulative"` → `"non-cumulative"` instead of a whole
  phrase); C rewrote whole sentences, which defeats the point of a redline.
- **Kept A.** B's gain costs about 25% more and 4–5s more per request. Substance
  was comparable on a read-through, but this run doesn't measure legal quality.
- **Limits.** One run per cell; quote length is a proxy for reviewability. Next:
  `--repeat` runs to measure variance, and a lawyer-graded or LLM-judged rubric for
  substance.

```bash
python scripts/eval_ai_prompts.py --yes                 # 15 paid calls
python scripts/eval_ai_prompts.py --yes --repeat 3 --out results.json
```

## Project layout

```
app/
  core/          pure logic: tokenizer, text helpers, change engine, remap
  api/           HTTP routes: documents (+ PATCH, history), suggestions, AI suggestions
  ai.py          Claude prompt, output schema, Suggester interface, selection resolving
  store.py       in-memory state, locking, suggestions, history
  models.py      request/response JSON shapes
  errors.py      error types --> {error, code, error_code, details}
  main.py        app wiring and error handlers
scripts/
  eval_ai_prompts.py   compare AI system prompts on sample contracts (live calls)
tests/           engine, remap, AI, and API tests (incl. 10MB performance cases)
static/          front end (placeholder)
```
