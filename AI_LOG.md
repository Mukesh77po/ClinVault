# AI log

## Phase 1 — profile
- Inspected the ZIP without printing patient rows or identifiers.
- First-pass timestamp validation treated timestamps as invalid dates. Corrected the profile to validate the written calendar-date portion; date-only comparison is the proposed rule.
- No implementation changes were made before approval.

## Phase 2 — ingestion and normalization
- Added a DuckDB CLI pipeline with per-file accepted/rejected/removed accounting,
  pseudonymous row issues, exact-duplicate removal, same-key conflict flags,
  date validation, death-date flags, and explicit unit normalization.
- An initial batched `executemany` full-data run exceeded 10 minutes. Replaced
  normalized row inserts with temporary CSV staging plus DuckDB `COPY`; staging
  rows contain pseudonyms rather than source identifiers.
- Initially mapped only the observed metformin RxNorm code, leaving many
  descriptions unmapped. Reviewed the product descriptions and expanded the
  explicit code-to-ingredient table, including multi-ingredient products;
  brand-only or ambiguous descriptions remain flagged as unmapped.
- The first full-data attempt ended with a shell error and left a partial database
  in a temporary folder. Left it untouched and reran to a fresh temporary output.
- Full run: 1,891,032 input rows = 1,875,073 accepted + 14,710 rejected +
  1,249 exact duplicates removed. Rejections were 70 STOP-before-START
  medications and 14,640 unsupported unit conversions. After expanding the
  ingredient table from product descriptions, 145 codes are mapped and 1,431
  medication rows across 16 ambiguous/brand-only codes remain accepted and
  reported as unmapped.
- Same-key conflict flags covered 6,332 medication rows and 15,454 observation
  rows. Post-death events were retained and flagged.
- `python -m pytest -q`: 2 passed. No raw source values were used in test output.

## Phase 3 — privacy
- Added stable HMAC-derived, non-zero per-patient date shifts across patient,
  condition, medication, and observation dates; `--no-date-shift` supports
  verification runs. Per-event and per-STOP ages are computed from original
  dates before shifting.
- Added a leap-day boundary test: shifted dates would imply age 21, while the
  stored completed age from the original event date remains 20.
- Enforced an explicit table/column allowlist. Dropped row-signature columns
  and all free-text observation values (108,308 rows); the dropped-row count is
  reported without retaining the text.
- Re-ran the full data with date shifting enabled; row accounting remained
  1,891,032 = 1,875,073 accepted + 14,710 rejected + 1,249 removed. Inspected
  the resulting schemas: no text or payload-signature columns remain.
- `python -m pytest -q`: 4 passed, including stable/non-zero shifts and an
  unshifted verification run.

## Phase 4 — query API
- Added a FastAPI aggregate-count endpoint with typed, extra-forbidden filters,
  parameterized SQL, distinct-patient counts, and suppression for counts or
  complements below 10. No row-level route or SQL input exists.
- Added a synthetic end-to-end research-query test, including strict later-day
  semantics and strict `> 5.7`; zero, small, and small-complement results all
  return the same count-free refusal.
- Documented differencing/overlap attacks and mitigations as not implemented.
- `python -m pytest -q`: 7 passed.

## Phase 5 — break tests
- Added synthetic bad-unit, impossible-date, pre-birth event, unknown-patient,
  single-patient query, differencing, and same-day lab cases with documented
  responses in `BREAK_IT.md`.
- Confirmed the differencing limitation in the test: allowed overlapping
  cohorts of 10 and 11 both return counts, revealing a one-person difference.
- `python -m pytest -q`: 9 passed.

## Phase 6 — privacy canary
- Added `python -m clinvault canary`, which copies input data to a temporary
  directory, plants unique fake patient/name/address/SSN/licence/passport values,
  runs the pipeline, and scans every generated file plus every database text
  column. A hit returns a non-zero result without echoing a marker.
- Added tests for a clean canary run and a deliberately leaking database.
- Full-data canary passed: 9 markers scanned across 6 output files and 21
  database text columns; no matches.
- `python -m pytest -q`: 11 passed.

## Phase 7 — verification and ship
- Added an independent plain-Python CSV computation and a verifier that compares
  it with fresh shifted and unshifted DuckDB runs. It emits the answer only when
  the same count/complement suppression thresholds permit it.
- Kept the independent calculation isolated from the pipeline, normalized
  tables, and ingredient lookup; it uses the raw medication description so
  recognizable metformin combination products are included.
- Added hand-worked tests for a combination product, mmol/mol conversion,
  impossible dates, unknown patients, and the `--as-of` boundary.
- Added a 20-patient synthetic reusability test with different identifiers;
  both engine modes and the raw-file computation match.
- Added `demo.sh` and completed README/DESIGN documentation.
- Full-data verification matched the independent Python result in both shifted
  and unshifted runs. The answer was 66 and passed the API's count/complement
  suppression thresholds. Direct pipeline runs in both modes had identical
  row accounting: 1,875,073 accepted, 14,710 rejected, 1,249 removed.
- Final `python -m pytest -q`: 17 passed.

## Follow-up — FastAPI form
- Added a self-contained HTML research form to the existing FastAPI app. It
  posts to the same typed aggregate filter and suppression code; no external
  scripts or patient-level data are used.
- Added page tests for a successful aggregate response and the refusal case.
- Diagnosed the reported 503 before changing the UI: the running server pointed
  at `.\out\clinvault.duckdb`, which did not exist because prior full-data runs
  had used temporary output folders. The form request was correct and no DB
  connection/file lock was involved; the API returned its generic missing-DB
  response. Ran the pipeline into the configured `out` folder.
- Resolved the configured DB path at app startup, separated refusal/invalid/
  unavailable UI messages, and confirmed the real-data page returns 66.
- Final `python -m pytest -q`: 18 passed.
- Checked the Bash demo end-to-end. Git Bash lacked the `python` command, and
  its environment did not forward a port variable to Windows `python.exe`;
  added interpreter selection and passed the port as an argument. The rerun
  passed 18 tests, built the real-data output, and returned `{"count":66}`.
