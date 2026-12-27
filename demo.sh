#!/usr/bin/env bash
set -euo pipefail

DATA_DIR="${1:-./data}"
OUT_DIR="${2:-./out}"
PORT="${CLINVAULT_DEMO_PORT:-8000}"

python -m pytest -q
python -m clinvault run --data "$DATA_DIR" --out "$OUT_DIR"

python -m clinvault serve \
  --db "$OUT_DIR/clinvault.duckdb" \
  --host 127.0.0.1 \
  --port "$PORT" &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT

curl --silent --show-error --retry 20 --retry-connrefused --retry-delay 1 \
  --header 'Content-Type: application/json' \
  --data '{"diagnosis_code":"44054006","drug_ingredient":"metformin","lab_code":"4548-4","lab_value_gt":5.7,"lab_unit":"%","after_first_drug":true,"min_age_at_first_drug":18}' \
  "http://127.0.0.1:${PORT}/aggregate-count"
printf '\n'
