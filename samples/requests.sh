#!/usr/bin/env bash
# Sample requests: every endpoint, the search -> edit loop, tracked changes, and each error.
#
# Each step prints the request, the status (checked against what's expected) and
# the response. It creates its own document, so it runs against any server, and
# exits non-zero if any status differs: it doubles as a smoke test.
#   ./samples/requests.sh                                  # server at http://localhost:8000
#   BASE_URL=http://localhost:9000 ./samples/requests.sh   # somewhere else
#   AI=1 ./samples/requests.sh                             # also one live Claude call (~$0.03)
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"
RESPONSE="$(mktemp)"
trap 'rm -f "$RESPONSE"' EXIT
FAILURES=0

if ! curl -sf "$BASE_URL/health" > /dev/null; then
  echo "No server at $BASE_URL. Start it first: uvicorn app.main:app --reload" >&2
  exit 1
fi

section() { printf '\n\n=== %s\n' "$1"; }

# request EXPECTED_STATUS METHOD PATH [JSON_BODY] [IF_MATCH_VERSION]
request() {
  local expected=$1 method=$2 path=$3 body=${4:-} version=${5:-}
  printf '\n--- %s %s' "$method" "$path"
  local args=(-s -o "$RESPONSE" -w '%{http_code}' -X "$method" "$BASE_URL$path")
  if [ -n "$version" ]; then
    printf '   If-Match: "%s"' "$version"
    args+=(-H "If-Match: \"$version\"")
  fi
  echo
  if [ -n "$body" ]; then
    echo "$body"
    args+=(-H 'Content-Type: application/json' -d "$body")
  fi
  local status
  status=$(curl "${args[@]}")
  if [ "$status" = "$expected" ]; then
    echo "-> $status (as expected)"
  else
    echo "-> $status (EXPECTED $expected)"
    FAILURES=$((FAILURES + 1))
  fi
  python3 -m json.tool < "$RESPONSE"
}

# Read a field from the last response:  field id   /   field suggestions.0.id
field() {
  python3 -c '
import json, sys
value = json.load(open(sys.argv[1]))
for key in sys.argv[2].split("."):
    value = value[int(key)] if key.isdigit() else value[key]
print(value)' "$RESPONSE" "$1"
}


section "1. Health check"
request 200 GET /health


section "2. Create a document (ETag: \"1\")"
request 201 POST /documents \
  '{"title": "Payment Terms", "author": "alice",
    "text": "The Customer shall pay the Customer fee within 30 days. Either party may terminate on 30 days'"'"' notice."}'
DOC=$(field id)

section "3. Read it"
request 200 GET "/documents/$DOC"


section "4. Search all documents (or a chosen set with document_ids)"
request 200 GET "/documents/search?q=30%20days&document_ids=$DOC"

section "5. Search one document, paginated"
request 200 GET "/documents/$DOC/search?q=customer&limit=1&offset=1"


section "6. Edit in one call (PATCH = suggest + self-accept): context, range and occurrence \"all\", all or nothing"
request 200 PATCH "/documents/$DOC" '{
  "author": "alice",
  "note": "45-day payment terms; party renamed",
  "changes": [
    {"operation": "replace", "target": {"text": "30 days", "context": "within 30 days."}, "replacement": "45 days"},
    {"operation": "replace", "target": {"start": 0, "end": 3}, "replacement": "This"},
    {"operation": "replace", "target": {"text": "Customer", "occurrence": "all"}, "replacement": "Client"}
  ]
}' 1

section "7. History: every version, who wrote it and who accepted it"
request 200 GET "/documents/$DOC/history"


section "8. Search, then send the hit straight back as an edit (text + occurrence + version)"
request 200 GET "/documents/$DOC/search?q=30%20days"
HIT_VERSION=$(field hits.0.version)
# Python writes the JSON, so a matched_text with quotes or line breaks is escaped correctly.
CHANGE=$(python3 -c '
import json, sys
hit = json.load(open(sys.argv[1]))["hits"][0]
print(json.dumps({"author": "alice", "changes": [
    {"target": {"text": hit["matched_text"], "occurrence": hit["occurrence"]},
     "replacement": "60 days"}]}, indent=2))' "$RESPONSE")
request 200 PATCH "/documents/$DOC" "$CHANGE" "$HIT_VERSION"


section "9. Tracked changes: bob suggests two changes; the document does not change (v3)"
request 201 POST "/documents/$DOC/suggestions" '{
  "author": "bob",
  "note": "Clarity",
  "changes": [
    {"target": {"text": "Client fee"}, "replacement": "Client fees"},
    {"target": {"text": "terminate"}, "replacement": "terminate this Agreement"}
  ]
}' 3
SUG1=$(field suggestions.0.id)
SUG2=$(field suggestions.1.id)

section "10. List pending suggestions (status=pending|accepted|rejected|outdated|all)"
request 200 GET "/documents/$DOC/suggestions?status=pending"

section "11. Accept one: a new version (v4), credited to bob, accepted by alice"
request 200 POST "/documents/$DOC/suggestions/$SUG1/accept" '{"reviewer": "alice"}' 3

section "12. Reject the other (its position had already moved with the accepted edit)"
request 200 POST "/documents/$DOC/suggestions/$SUG2/reject" '{"reviewer": "alice"}'


section "13. Outdated: two people suggest alternatives for the same words; accepting one retires the other"
request 201 POST "/documents/$DOC/suggestions" \
  '{"author": "bob", "changes": [{"target": {"text": "45 days"}, "replacement": "30 days"}]}' 4
SUG_A=$(field suggestions.0.id)
request 201 POST "/documents/$DOC/suggestions" \
  '{"author": "carol", "changes": [{"target": {"text": "within 45 days"}, "replacement": "within sixty (60) days"}]}' 4
request 200 POST "/documents/$DOC/suggestions/$SUG_A/accept" '{"reviewer": "alice"}' 4
request 200 GET "/documents/$DOC/suggestions?status=outdated"


section "14. AI suggestions (Claude proposes; nothing changes until a person accepts)"
if [ "${AI:-0}" = 1 ]; then
  request 201 POST "/documents/$DOC/suggestions/ai" \
    '{"instruction": "We are the Client. Give us more time to pay."}' 5
else
  echo "Skipped: a live Claude call. Run with AI=1 to include it."
fi


section "15. Errors: 400 INVALID_PAYLOAD (unknown field: a typo is not silently ignored)"
request 400 PATCH "/documents/$DOC" \
  '{"author": "alice", "changes": [{"target": {"text": "Client", "occurrence": 1}, "replacment": "Buyer"}]}' 5

section "16. Errors: 400 INVALID_PAYLOAD (occurrence and context together)"
request 400 PATCH "/documents/$DOC" \
  '{"author": "alice", "changes": [{"target": {"text": "Client", "occurrence": 1, "context": "This Client"}, "replacement": "Buyer"}]}' 5

section "17. Errors: 400 INVALID_PAYLOAD (search query with no words)"
request 400 GET "/documents/search?q=%21%21%21"

section "18. Errors: 403 AGENT_MUST_SUGGEST (agents cannot edit directly)"
request 403 PATCH "/documents/$DOC" \
  '{"author": "claude", "author_type": "agent", "changes": [{"target": {"text": "Client", "occurrence": 1}, "replacement": "Buyer"}]}' 5

section "19. Errors: 404 DOCUMENT_NOT_FOUND"
request 404 GET /documents/doc_missing

section "20. Errors: 404 SUGGESTION_NOT_FOUND"
request 404 POST "/documents/$DOC/suggestions/sug_missing/accept" '{"reviewer": "alice"}' 5

section "21. Errors: 409 SUGGESTION_NOT_PENDING (already rejected)"
request 409 POST "/documents/$DOC/suggestions/$SUG2/accept" '{"reviewer": "alice"}' 5

section "22. Errors: 412 VERSION_CONFLICT (If-Match names an old version)"
request 412 PATCH "/documents/$DOC" \
  '{"author": "alice", "changes": [{"target": {"text": "Client", "occurrence": 1}, "replacement": "Buyer"}]}' 1

section "23. Errors: 422 AMBIGUOUS_MATCH (lists each match with a context to retry with)"
request 422 PATCH "/documents/$DOC" \
  '{"author": "alice", "changes": [{"target": {"text": "Client"}, "replacement": "Buyer"}]}' 5

section "24. Errors: 422 TEXT_NOT_FOUND (case-sensitive: \"client\" is not \"Client\")"
request 422 PATCH "/documents/$DOC" \
  '{"author": "alice", "changes": [{"target": {"text": "client"}, "replacement": "buyer"}]}' 5

section "25. Errors: 422 OVERLAPPING_CHANGES"
request 422 PATCH "/documents/$DOC" \
  '{"author": "alice", "changes": [
     {"target": {"text": "Client shall"}, "replacement": "Buyer must"},
     {"target": {"text": "shall pay"}, "replacement": "must pay"}]}' 5

section "26. Errors: 422 INVALID_RANGE"
request 422 PATCH "/documents/$DOC" \
  '{"author": "alice", "changes": [{"target": {"start": 0, "end": 99999}, "replacement": "x"}]}' 5

section "27. Errors: 422 INVALID_RANGE for an AI selection (checked before any model call, so free)"
request 422 POST "/documents/$DOC/suggestions/ai" \
  '{"instruction": "Tighten this", "selection": {"start": 0, "end": 99999}}' 5

section "28. Errors: 428 PRECONDITION_REQUIRED (a write without If-Match)"
request 428 PATCH "/documents/$DOC" \
  '{"author": "alice", "changes": [{"target": {"text": "Client", "occurrence": 1}, "replacement": "Buyer"}]}'


section "Done"
if [ "$FAILURES" -eq 0 ]; then
  echo "Every status matched what was expected."
else
  echo "$FAILURES request(s) returned an unexpected status." >&2
  exit 1
fi
