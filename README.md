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
