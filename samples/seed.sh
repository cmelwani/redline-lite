#!/usr/bin/env bash
# Load the ten sample contracts into a running Redline Lite server.
#
# The store is in memory, so run this after every server restart.
#   ./samples/seed.sh                                  # server at http://localhost:8000
#   BASE_URL=http://localhost:9000 ./samples/seed.sh   # somewhere else
#   LARGE=1 ./samples/seed.sh                          # also add one ~10 MB document
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"
CONTRACTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/contracts"

die() {
  echo "seed.sh: $*" >&2
  exit 1
}

curl -sf "$BASE_URL/health" > /dev/null \
  || die "no server at $BASE_URL. Start it first: uvicorn app.main:app --reload"

# file name (without .txt) : title shown in the UI
CONTRACT_LIST=(
  "msa:Master Services Agreement"
  "nda:Mutual Non-Disclosure Agreement"
  "sow:Statement of Work No. 1"
  "saas:SaaS Subscription Agreement"
  "dpa:Data Processing Addendum"
  "license:Software License Agreement"
  "consulting:Independent Contractor Agreement"
  "reseller:Reseller Agreement"
  "employment:Employment Offer Letter"
  "lease:Commercial Office Lease"
)

printf '%-7s  %-34s  %7s\n' "ID" "TITLE" "CHARS"
for entry in "${CONTRACT_LIST[@]}"; do
  name=${entry%%:*}
  title=${entry#*:}
  file="$CONTRACTS/$name.txt"
  [[ -f "$file" ]] || die "missing contract file $file"

  # Python builds the JSON so quotes and newlines in the contract are escaped.
  response=$(
    python3 -c 'import json, sys
print(json.dumps({"text": open(sys.argv[1], encoding="utf-8").read(),
                  "title": sys.argv[2], "author": "seed"}))' "$file" "$title" \
      | curl -sS -X POST "$BASE_URL/documents" \
          -H 'Content-Type: application/json' --data-binary @- -w '\n%{http_code}'
  )
  status=${response##*$'\n'}
  body=${response%$'\n'*}
  [[ "$status" == 201 ]] || die "POST /documents for $name.txt returned HTTP $status: $body"

  python3 -c 'import json, sys
d = json.loads(sys.argv[1])
print("%-7s  %-34s  %7d" % (d["id"], d["title"][:34], len(d["text"])))' "$body"
done

# ---------- Optional: one ~10 MB document, to try the API at the brief's scale ----------

if [[ "${LARGE:-0}" == 1 ]]; then
  body_file=$(mktemp)
  trap 'rm -f "$body_file"' EXIT
  # The ten samples repeated under numbered PART headings until the text passes 10 MB.
  python3 - "$CONTRACTS" > "$body_file" <<'PY'
import json, pathlib, sys
samples = [p.read_text(encoding="utf-8") for p in sorted(pathlib.Path(sys.argv[1]).glob("*.txt"))]
parts, size, n = [], 0, 0
while size < 10_000_000:
    text = f"PART {n + 1}\n\n{samples[n % len(samples)]}\n\n"
    parts.append(text)
    size += len(text)
    n += 1
print(json.dumps({"title": "Large Agreement (10 MB)", "author": "seed", "text": "".join(parts)}))
PY
  response=$(curl -sS -X POST "$BASE_URL/documents" -H 'Content-Type: application/json' \
    --data-binary "@$body_file" -o /dev/null -w '%{http_code} %{time_total}')
  [[ "${response%% *}" == 201 ]] || die "POST /documents (large) returned HTTP ${response%% *}"
  printf '\nLarge Agreement (10 MB): created and indexed in %.2fs\n' "${response#* }"
fi

cat <<EOF

Loaded ${#CONTRACT_LIST[@]} contracts into $BASE_URL. Open $BASE_URL in a browser, or try:
  curl -s $BASE_URL/documents | python3 -m json.tool
  curl -s "$BASE_URL/documents/search?q=thirty%20(30)%20days&limit=5" | python3 -m json.tool
EOF
