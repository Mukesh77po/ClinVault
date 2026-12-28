# ClinVault design and limits

## Design

The CLI reads the four CSVs, validates and normalizes dates/units, and writes
accepted records to DuckDB. A row is accepted, rejected, or removed, and
aggregate rule counts preserve the reason. Exact duplicates are removed;
same-key rows with different payloads are retained and flagged. RxNorm products
map to one or more generic ingredients using a local table.

Before output, IDs are HMAC-SHA256 pseudonyms and all stored dates receive one
stable, non-zero shift per patient. Event ages are calculated from original
dates and stored before shifting, so age-at-event queries are not changed by
leap-day boundaries. A table/column allowlist removes payload signatures and
text-valued observations from the published database. API requests accept only
typed diagnosis, drug, lab, and age filters; SQL is fixed in code and values
are bound parameters. A small HTML form is served by FastAPI and calls the same
count logic; it has no build step, external scripts, or row-level output.

## Limits and follow-up

Counts below 10 and counts whose complement is below 10 are refused. This
prevents one small query from revealing a small group, but does **not** prevent
differencing or overlapping-query attacks. For example, two individually
allowed cohorts that differ by one person can be subtracted to infer that
person's membership. This protection is **not implemented**. A production
service should add per-user query logging, overlap checks, rate limits, and
possibly noise or coarse rounding before exposing the API.

The API has no authentication, user-specific query budget, overlap detection,
or differential privacy. It should remain local/trusted until those controls
exist. Sixteen medication codes with ambiguous or brand-only descriptions
remain explicitly unmapped. Text lab results are counted and dropped from the
published database to avoid emitting uncontrolled free text; numeric lab
queries remain available.

`python -m clinvault verify` also computes the research cohort directly from
the raw CSVs in standard Python and compares that result with fresh shifted and
unshifted DuckDB runs. The independent calculation reads only the four raw CSVs
and standard-library code: it identifies metformin from the product description
and applies the explicit HbA1c conversion rule. It does not import the pipeline,
read the ingredient lookup table, or use cleaned data.

## AI log summary

AI assisted with profiling, implementation, and synthetic tests. It initially
misread timestamp fields as invalid dates and first used a slow insert path;
both were corrected and recorded in `AI_LOG.md`. Unverified drug identities and
non-convertible units were deliberately left unmapped/rejected rather than
guessed.
