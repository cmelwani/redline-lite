# Redline Lite

Redline Lite is a small service for redlining documents. Instead of editing a
document directly, people (or an AI agent) propose changes as suggestions, and a
reviewer accepts or rejects them. Every accepted change creates a new version, so
you can always see who changed what.

What it supports:

- Replacing text by quoting it, or by character range. If the quote appears more
  than once, you pick which one with `occurrence` or `context`.
- Bulk changes. These are all or nothing: if one change fails, none of them are applied.
- Suggestions stay in the right place when other edits land before them. If someone
  rewrites the text a suggestion points at, it gets marked `outdated`.
- History for every version: who wrote the change and who accepted it.
- Optimistic concurrency with `ETag` / `If-Match` on every write.

Stack: Python 3.12, FastAPI, Pydantic, pytest. Storage is in memory.

## Quick start

### Prerequisites

- **Python 3.12.** Check with `python3.12 --version`. If it's missing:
  - macOS: `brew install python@3.12` (needs [Homebrew](https://brew.sh))
  - Ubuntu/Debian: `sudo apt install python3.12 python3.12-venv`
  - Windows: install from [python.org](https://www.python.org/downloads/), then use
    `py -3.12` in place of `python3.12` and `.venv\Scripts\activate` to activate
- **curl**, for `seed.sh` and `requests.sh` (preinstalled on macOS and most Linux).
- **An Anthropic API key**, only for the AI suggestions endpoint. Everything else,
  including the tests, runs without one.

### Run it

From the `redline-lite` repository:
```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export ANTHROPIC_API_KEY=your-key    # only needed for the AI endpoint
uvicorn app.main:app --reload        # UI at http://localhost:8000, API docs at /docs
./samples/seed.sh                    # in another terminal, loads the sample contracts (re-run after a restart)
LARGE=1 ./samples/seed.sh            # same, plus one ~10MB document to try the API at scale
./samples/requests.sh                # calls every endpoint and checks the status codes
pytest -q                            # to run tests
```

## Usage

A short walkthrough with curl. On a fresh server the first document is `doc_1`
(if you ran `seed.sh`, use the `id` from the create response instead).

Create a document. The response has `ETag: "1"`, which is its version:

```bash
curl -i -X POST localhost:8000/documents -H 'Content-Type: application/json' \
  -d '{"title": "NDA", "text": "The Recipient shall keep the information confidential for 2 years.", "author": "alice"}'
```

Suggest a change. The document doesn't change yet, but you get a `preview`:

```bash
curl -X POST localhost:8000/documents/doc_1/suggestions -H 'Content-Type: application/json' -H 'If-Match: "1"' \
  -d '{"author": "bob", "changes": [{"target": {"text": "2 years"}, "replacement": "5 years"}], "note": "Longer term"}'
```
```json
{"suggestions": [{"id": "sug_1", "status": "pending", ...}],
 "preview": "The Recipient shall keep the information confidential for 5 years."}
```

Accept it. This creates version 2:

```bash
curl -i -X POST localhost:8000/documents/doc_1/suggestions/sug_1/accept -H 'Content-Type: application/json' -H 'If-Match: "1"' \
  -d '{"reviewer": "alice"}'
```

Anything still sent with `If-Match: "1"` now fails, because the document has moved on:

```json
{"error": "Document is at version 2; the request was based on version 1",
 "code": 412, "error_code": "VERSION_CONFLICT",
 "details": {"current_version": 2, "expected_version": 1}}
```

The author can also edit directly with `PATCH`, which suggests and accepts in one step:

```bash
curl -X PATCH localhost:8000/documents/doc_1 -H 'Content-Type: application/json' -H 'If-Match: "2"' \
  -d '{"author": "alice", "changes": [{"target": {"text": "Recipient"}, "replacement": "Receiving Party"}]}'
```

The history shows who wrote and who accepted each version:

```bash
curl localhost:8000/documents/doc_1/history
```
```json
{"versions": [
  {"version": 1, "author": "alice", "accepted_by": null, ...},
  {"version": 2, "author": "bob", "accepted_by": "alice",
   "changes": [{"old_text": "2 years", "new_text": "5 years", ...}]},
  {"version": 3, "author": "alice", "accepted_by": "alice",
   "changes": [{"old_text": "Recipient", "new_text": "Receiving Party", ...}]}]}
```

`./samples/requests.sh` runs through every endpoint and error case.

## API

| Method & path | What it does |
|---|---|
| `POST /documents` | Create a document. Returns `201`, `ETag: "1"` and a `Location` header |
| `GET /documents` | List documents (without their text), most recently updated first |
| `GET /documents/{id}` | Get a document. The `ETag` is its version |
| `GET /documents/search?q=` | Phrase search across all documents, or only the ones in `document_ids` (comma-separated). Supports `limit` (up to 100) and `offset` |
| `GET /documents/{id}/search?q=` | Phrase search within one document. Same `limit` and `offset` |
| `PATCH /documents/{id}` | Edit in one call: the author suggests and accepts their own changes and gets the updated text back. Humans only |
| `POST /documents/{id}/suggestions` | Propose changes. Returns the pending suggestions and a `preview`; the document doesn't change |
| `GET /documents/{id}/suggestions?status=` | List suggestions (`pending` by default, or `accepted`, `rejected`, `outdated`, `all`) |
| `POST /documents/{id}/suggestions/{sid}/accept` | Apply a suggestion as a new version and get the updated text |
| `POST /documents/{id}/suggestions/{sid}/reject` | Close a suggestion without applying it |
| `GET /documents/{id}/history` | Every version: author, author type, who accepted it and the exact changes |
| `POST /documents/{id}/suggestions/ai` | Ask Claude for redlines with `{instruction, selection?}`. Returns pending agent suggestions and a `preview` |
| `GET /health` | Liveness check |

Writes that depend on what the client last read (`PATCH`, suggest, accept, AI suggest)
require `If-Match: "<version>"`.

## Errors

All errors come back in the same shape:
`{"error": str, "code": int, "error_code": str, "details"?: {...}}`.
`code` is the HTTP status, and `error_code` is a fixed reason you can check for in client code.

| Status | `error_code` | When |
|---|---|---|
| 400 | `INVALID_PAYLOAD` | The request is malformed: bad JSON, an unknown field, `occurrence: 0`, a change that doesn't change anything, or a bad `If-Match` |
| 403 | `AGENT_MUST_SUGGEST` | An agent called `PATCH` (agents can only suggest) |
| 404 | `DOCUMENT_NOT_FOUND`, `SUGGESTION_NOT_FOUND`, `ROUTE_NOT_FOUND` | |
| 409 | `SUGGESTION_NOT_PENDING` | Accepting or rejecting a suggestion that's already been resolved or is outdated |
| 412 | `VERSION_CONFLICT` | `If-Match` doesn't match the current version |
| 422 | `TEXT_NOT_FOUND`, `AMBIGUOUS_MATCH`, `OVERLAPPING_CHANGES`, `INVALID_RANGE` | The change is valid but can't be applied to this document |
| 422 | `DOCUMENT_TOO_LARGE_FOR_AI` | An AI request on a document over 200k characters without a `selection` |
| 428 | `PRECONDITION_REQUIRED` | A write without `If-Match` |
| 500 | `INTERNAL_ERROR` | Something unexpected went wrong. The details are logged but not returned |
| 502 | `AI_SUGGESTION_FAILED` | The model's answer couldn't be used. `details.cause` says why (e.g. `AMBIGUOUS_MATCH`, `REFUSAL`) |
| 503 | `AI_UNAVAILABLE` | The Anthropic SDK or credentials aren't set up |

The difference between 400 and 422: a 400 means the request itself is malformed,
and a 422 means the request is fine but doesn't fit the document's text.

Validation errors also don't echo the request body back. Otherwise a missing field
on a 10MB request would send 10MB back in the error.

## Design decisions

- **Every edit is a suggestion first.** Only accepting a suggestion changes a document's
  text, so every version can be traced to who suggested it and who accepted it.
  `PATCH` is a shortcut through the same path, not a way around it: the author
  suggests and accepts in one step.
- **Agents can't use `PATCH`.** An agent can only suggest, so a person always
  accepts its changes. `PATCH` from an agent returns `403 AGENT_MUST_SUGGEST`.
- **Changes quote text.** You can target a change by character range, but quoting
  the text is the main way. A quote is checked against the document, so if the text
  has changed you get an error instead of an edit in the wrong place. If a quote
  matches more than once, `AMBIGUOUS_MATCH` lists each match with some surrounding
  text so you can pick one with `occurrence` or `context`.
- **Bulk changes are all or nothing.** If one change in a request can't be applied,
  none are. You never end up with half a redline applied.
- **Every write needs `If-Match`.** Without it, two people editing the same version
  could overwrite each other without knowing. It's required (`428` if missing) rather
  than optional, so a client can't skip the check by accident.
- **Suggestions move with the text.** When a suggestion is accepted, the other pending
  suggestions are shifted to their new positions. If the text a suggestion points at
  was rewritten, it's marked `outdated` instead of being applied to the wrong text.
- **One operation: replace.** A delete is a replace with `""`, and an insert is a
  replace on an empty range. The `operation` field is there so other operations can
  be added later without a new endpoint.

## API design

- **Reads and writes are separate.** Every `GET` is safe to repeat and never changes
  anything; every change goes through `POST` or `PATCH` and needs `If-Match`.
- **Documents and suggestions are resources.** They have URLs (`/documents/{id}`,
  `/documents/{id}/suggestions/{sid}`) and are created with `POST` to their collection.
  History is a read-only view of a document (`/documents/{id}/history`).
- **Accept and reject are actions, on purpose.** They're `POST …/{sid}/accept` and
  `…/reject` rather than `PATCH {"status": "accepted"}`, because accepting isn't a field
  update: it creates a new document version, re-anchors the other suggestions, and
  writes history. An action endpoint says that honestly, and it can take its own
  inputs (`reviewer`, `If-Match`). The rule I used: resources for things, actions for
  state transitions with side effects.
- **`PATCH /documents/{id}` edits the document,** which is what `PATCH` means: a
  partial change to a resource. It takes a list of changes, as in the brief's example,
  and returns the updated document.
- **Versioning uses standard HTTP.** The version is the `ETag`, sent back in
  `If-Match`, rather than a field in the body: `412` if it's stale and `428` if it's
  missing, so any HTTP client or proxy understands it.
- **Search lives under `/documents`.** `GET /documents/search` searches the collection,
  and `GET /documents/{id}/search` searches one document. `/documents/search` is
  registered before `/documents/{id}` so it isn't read as a document called "search".
- **Errors have one shape** (`error`, `code`, `error_code`, `details`), so clients
  can branch on `error_code` instead of parsing messages.

## Search

- **What matches:** whole words, ignoring case and punctuation between them. A
  phrase matches only when its words are next to each other, so `thirty days` doesn't
  match "thirty (30) days" but `thirty (30) days` does. Results quote the original
  text exactly.
- **Results are ready-made edits.** Each hit has `matched_text`, the document
  `version`, and an `occurrence` counted the same way the change engine counts. A hit
  can be sent straight back as a change target (`text` + `occurrence`, with the
  version in `If-Match`). The UI's "click a hit to edit" is built on this.
- **How it's ranked:** documents with more matches first, then by position. There's
  no relevance scoring (like BM25). For redlining you search to find the exact clauses
  to change, not to rank documents, and match-count ordering is predictable.
- **Index:** a positional inverted index (word → document → word positions), so a
  phrase is found by checking that each word sits right after the previous one,
  without reading the text. The index is kept up to date on create and on every
  accept, which is the only way text changes, so it can't drift from the document.

Trade-offs of the index:

| | With the index | Scanning the text |
|---|---|---|
| Phrase search, 10MB document | 174ms | 1,083ms |
| Cost to build | about 0.7s per 10MB, on create and on every accept | none |
| Memory | tens of MB per 10MB document (positions in compact `array('i')`) | none |

- It pays off when you search more often than you edit, which fits reviewing
  contracts. A write-heavy workload would want **incremental re-indexing** (re-index
  only the changed spans) instead of re-indexing the whole document on every accept.
- `scan_search` is kept as a reference: tests check that the index and a full scan
  return the same results on the sample contracts.
- **No streaming.** Documents are held in memory whole. Streaming or chunked
  indexing would come in with disk or database storage, where a document doesn't
  have to fit in RAM.

## AI suggestions

`POST /documents/{id}/suggestions/ai` asks Claude (`claude-opus-5-5`) to suggest
redlines. The AI is just another author, so a person still has to accept its changes.

- The model returns changes in the same format as people: `{text, context, replacement, rationale}`.
  It quotes text instead of using character offsets, which models are bad at. If a
  quote doesn't match, you get `TEXT_NOT_FOUND` or `AMBIGUOUS_MATCH`, never an edit
  in the wrong place.
- All or nothing. If any change can't be applied, nothing is saved and you get
  `502 AI_SUGGESTION_FAILED` with the reason. It's a 502 because the request was fine
  but the model's answer wasn't.
- With a `selection`, the model can only edit inside it. Its quotes are only matched
  against the selected text, so this is enforced by the code, not the prompt. It
  still sees 2,000 characters on each side for context.
- `If-Match`, the selection and the size limit are checked before calling the model,
  so bad requests cost nothing.
- The document is treated as data, not instructions. Refusals, cut-off answers and
  malformed output return a 502. Declined requests are retried on Anthropic's
  fallback model (`fallbacks: "default"`).
- Tests use a fake `Suggester` (injected with FastAPI `Depends`), so they don't need
  an API key or network.

### Prompt evaluation

`scripts/eval_ai_prompts.py` compares system prompts on five tasks from
`samples/contracts`, each asking for edits in one party's favor. Answers are scored with
the change engine, so the metrics are objective. One run per prompt and task,
15 live calls, about $0.75:

| Prompt | Usable answers | Valid changes | Changes per task | Avg quote (chars) | Avg latency | Avg cost |
|---|---|---|---|---|---|---|
| **A baseline** (shipped) | 5/5 | 48/48 | 9.6 | 49 | 14.8s | $0.043 |
| B drafting conventions + example | 5/5 | 52/52 | 10.4 | 33 | 19.2s | $0.054 |
| C minimal (4 lines) | 5/5 | 34/34 | 6.8 | 110 | 17.4s | $0.050 |

- **Correctness didn't depend on the prompt.** Every answer applied cleanly with all
  three. Structured outputs and the engine's validation guarantee that, not the prompt.
- **Reviewability did.** B's quotes were about a third shorter than A's in all five
  tasks (e.g. `"cumulative"` → `"non-cumulative"` instead of a whole phrase). C rewrote
  whole sentences, which defeats the point of a redline.
- **Kept A.** B costs about 25% more and takes 4–5s longer per request. The substance
  looked about the same on a read-through, but this eval doesn't measure legal quality.
- **Limits.** It's one run per prompt and task, and quote length is only a stand-in for
  how easy changes are to review. Next steps are `--repeat` runs to measure variance,
  and a lawyer-graded or LLM-judged rubric for substance.
- **Not covered yet:** prompt-injection cases (a contract whose text tells the model to
  do something else), a larger set of real contract tasks, different model evaluations, and reruns whenever the
  model version changes.

```bash
python scripts/eval_ai_prompts.py --yes                 # 15 paid calls
python scripts/eval_ai_prompts.py --yes --repeat 3 --out results.json
```

## Performance

The tests include 10–12MB documents to make sure large contracts stay fast. Timings
on an Apple M4 with Python 3.12 (best of 3):

| Operation | Time |
|---|---|
| Replace all 500k matches in a 12MB document | 0.82s |
| Index a 10MB document | 0.73s |
| Phrase search a 10MB document (200k hits) | 174ms (1,083ms without the index) |
| Re-anchor 1,000 pending suggestions after accepting 420k changes | 59ms |

What makes this work:

- Search uses a positional inverted index, so a phrase query looks up word positions
  instead of scanning the text. Positions are stored in compact arrays, so a 10MB
  document takes tens of MB of memory instead of hundreds.
- Re-anchoring suggestions after an accept uses binary search over the accepted
  changes. The first version looped over every change for every suggestion, and the
  same case took about 7.8s.
- `GET /documents` doesn't include document text, so listing stays small even with
  10MB documents.

Limits:

- Everything is in memory, so data is lost on restart and has to fit in RAM.
  `store.py` is the only place that holds state, so it could be swapped for a database.
- One lock covers all reads and writes, so requests are handled one at a time. That's
  fine for a single process, but it won't scale across many concurrent editors.
- Every accept re-indexes the whole document (about 0.7s for 10MB).
- A request can contain up to 100 changes, since each quoted change scans the
  document once.
- The AI endpoint only takes up to 200k characters without a `selection`.
- The UI shows documents over 200k characters in pages of 200k characters, because
  drawing 10MB of text in a browser freezes it. Search turns to the page with the hit,
  and every action still applies to the whole document.

## Future features

Search today only finds the exact words you type. Lawyers usually ask in their own
words ("can we terminate early?"), so the next step is search and questions that work
on meaning. These follow the same rules as the rest of the app: answers quote the
contract, and AI only suggests.

- **Semantic search.** Chunk contracts by clause and embed each one. Rank results with
  a hybrid score, mostly embedding similarity plus a small BM25 keyword weight, so rare
  exact terms like "perpetual" still surface. Choose the embedding model with a
  retrieval eval, and re-embed only the clauses an edit touches.
- **Ask a contract (RAG).** The LLM answers from the best-matching clauses and quotes
  them. Quotes that aren't in the contract are dropped, the same way AI suggestions
  are checked by the change engine.
- **Ask every contract.** "Which contracts have a non-compete?" runs as a background
  job that asks each contract separately, with a cheap model, and fills in one row per
  contract.
- **Our side.** Each contract calls the company something different ("the Customer",
  "Licensor"). The LLM suggests which party is us and a person confirms it, so
  questions and AI suggestions can be asked as "we".
- **Playbook review.** Check contracts against the company's rules (e.g. "liability
  capped at 12 months of fees"). Each broken rule becomes an agent suggestion in the
  normal review queue.

In production, embeddings would live in each company's own Postgres (pgvector) and
the LLM would run on Bedrock in the company's AWS account.

## Project layout

```
app/
  core/          pure logic: tokenizer, text helpers, change engine, remap, inverted index, search
  api/           HTTP routes: documents (+ PATCH, history), suggestions, AI suggestions, search
  ai.py          Claude prompt, output schema, Suggester interface, selection resolving
  store.py       in-memory state, locking, suggestions, history
  models.py      request/response JSON shapes
  errors.py      error types --> {error, code, error_code, details}
  main.py        app wiring and error handlers
samples/
  contracts/     ten sample contracts
  seed.sh        load the sample contracts into a running server
  requests.sh    call every endpoint and check the status codes
scripts/
  eval_ai_prompts.py   compare AI system prompts on sample contracts (live calls)
tests/           engine, remap, AI, and API tests (incl. 10MB performance cases)
static/          single-page UI for trying the API
```
