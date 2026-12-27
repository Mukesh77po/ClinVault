# Phase 5 — synthetic break tests

All cases below use synthetic inputs only. Run them with `python -m pytest -q`.
Pipeline responses are recorded as aggregate dispositions or safe rule codes;
no raw input value or patient identifier is written to the issue log.

| Case | Synthetic input | Observed response |
|---|---|---|
| HbA1c units | `100 mmol/mol` and a made-up unit | mmol/mol accepted and normalized to `11.3 %`; made-up unit rejected as `UNKNOWN_UNIT` |
| Bad dates | An impossible date and an event before birth | Rejected as `INVALID_DATE` and `EVENT_BEFORE_BIRTH` |
| Unknown patient | A condition referencing an absent patient | Rejected as `UNKNOWN_OR_MISSING_PATIENT`; issue log contains only an HMAC pseudonym |
| Single-patient query | One synthetic patient matches | HTTP 403, `{"detail":"Count suppressed for privacy."}`; no count returned |
| Differencing | Two overlapping synthetic cohorts have 10 and 11 patients | Both requests succeed with counts 10 and 11; the one-person difference gets through |
| Same-day lab | HbA1c is on the first metformin date | It does not satisfy `after_first_drug`; the tested cohort remains 10, not 11. A value exactly `5.7` is also excluded by strict `>` |

The differencing case is intentionally documented as a remaining weakness.
Per-user query logs, overlap checks, rate limits, and statistical noise are not
implemented.

Test coverage is in `tests/test_phase5.py` and `tests/test_api.py`.
