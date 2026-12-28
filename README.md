# ClinVault

ClinVault normalizes four clinical CSV files into DuckDB. Rows are accounted
for as accepted, rejected, or removed; identifiers are pseudonymized and dates
are shifted before the database is published.

## Setup

Python 3.11 or newer:

```powershell
python -m pip install -e ".[test]"
python -m pytest
```

## Run

Unzip the supplied archive, then point `--data` at the folder containing
`patients.csv`, `conditions.csv`, `medications.csv`, and `observations.csv`:

```powershell
python -m clinvault run --data ".\data" --out ".\out"
```

Dates are shifted by default using a stable, non-zero offset per patient.
Use `--no-date-shift` only for verification:

```powershell
python -m clinvault run --data ".\data" --out ".\out-unshifted" --no-date-shift
```

Set `CLINVAULT_HMAC_KEY` to reuse pseudonyms across output folders. Otherwise,
a local `.clinvault.key` is generated in the output folder.

## Aggregate API

Start the local aggregate API with:

```powershell
python -m clinvault serve --db ".\out\clinvault.duckdb"
```

It exposes only `POST /aggregate-count`. Requests use typed diagnosis, drug,
lab, and age filters; the API never accepts SQL or returns rows. Counts below
10, or with fewer than 10 patients in the complement, are refused.

Open `http://127.0.0.1:8000/` for a self-contained HTML form for the research
question. It uses the same aggregate query and suppression rules and loads no
external scripts or assets.

Differencing and overlapping-query attacks are still possible; query logging,
overlap checks, rate limits, and statistical noise are not implemented. Keep
the API local/trusted until those controls exist.

Synthetic malformed-input and query privacy cases, including the documented
differencing limitation, are described in `BREAK_IT.md`.

## Privacy canary

Run the canary against any input folder:

```powershell
python -m clinvault canary --data ".\data"
```

It copies the source files to a temporary directory, plants synthetic names,
addresses, and ID values, runs the pipeline, and scans every generated file
plus every text column in the DuckDB database. Any hit produces a non-zero exit
code and a generic error without echoing the canary value.

## Independent verification

The plain-Python verifier reads the original CSVs directly and compares its
answer with fresh shifted and unshifted DuckDB runs:

```powershell
python -m clinvault verify --data ".\data" --out ".\verification"
```

It writes only match flags and, when the API suppression rule permits it, the
aggregate research answer. It never writes patient-level details.

## Demo

From Bash (including Git Bash or WSL), run `bash demo.sh [data-folder]
[output-folder]`. If omitted, the script creates a fresh ignored output folder
under `outputs/` and uses port 8001. Set `CLINVAULT_DEMO_PORT` to override the
port. The script runs tests, builds the database, starts the local API, and
submits the research cohort query.
