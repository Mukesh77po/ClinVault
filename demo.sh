#!/usr/bin/env bash
set -euo pipefail

if command -v python >/dev/null 2>&1; then
  PYTHON=(python)
elif command -v python.exe >/dev/null 2>&1; then
  PYTHON=(python.exe)
elif command -v py >/dev/null 2>&1; then
  PYTHON=(py -3)
elif command -v python3 >/dev/null 2>&1; then
  PYTHON=(python3)
else
  echo "Python 3.11+ was not found on PATH." >&2
  exit 1
fi

DATA_DIR="${1:-./data}"
if [[ -n "${2:-}" ]]; then
  OUT_DIR="$2"
else
  OUT_DIR="./outputs/demo-$(date +%Y%m%d-%H%M%S)"
fi
PORT="${CLINVAULT_DEMO_PORT:-8001}"

"${PYTHON[@]}" -m pytest -q
"${PYTHON[@]}" -m clinvault run --data "$DATA_DIR" --out "$OUT_DIR"

"${PYTHON[@]}" -m clinvault serve \
  --db "$OUT_DIR/clinvault.duckdb" \
  --host 127.0.0.1 \
  --port "$PORT" &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT

"${PYTHON[@]}" - "$PORT" <<'PY'
import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

base = f"http://127.0.0.1:{sys.argv[1]}"
for _ in range(30):
    try:
        with urlopen(base + "/", timeout=1):
            break
    except (URLError, TimeoutError):
        time.sleep(1)
else:
    raise SystemExit("The local ClinVault API did not start.")

payload = {
    "diagnosis_code": "44054006",
    "drug_ingredient": "metformin",
    "lab_code": "4548-4",
    "lab_value_gt": 5.7,
    "lab_unit": "%",
    "after_first_drug": True,
    "min_age_at_first_drug": 18,
}
request = Request(
    base + "/aggregate-count",
    data=json.dumps(payload).encode(),
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    with urlopen(request, timeout=30) as response:
        print(response.read().decode())
except HTTPError as response:
    print(response.read().decode())
PY
