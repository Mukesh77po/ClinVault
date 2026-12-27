from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

import duckdb
import pytest

from clinvault import canary


def _write_csv(path: Path, headers: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _input_folder(root: Path) -> Path:
    data = root / "data"
    data.mkdir()
    _write_csv(
        data / "patients.csv",
        [
            "Id", "BIRTHDATE", "DEATHDATE", "SSN", "DRIVERS", "PASSPORT",
            "PREFIX", "FIRST", "LAST", "SUFFIX", "MAIDEN", "MARITAL",
            "RACE", "ETHNICITY", "GENDER", "BIRTHPLACE", "ADDRESS", "CITY",
            "STATE", "COUNTY", "ZIP", "LAT", "LON", "HEALTHCARE_EXPENSES",
            "HEALTHCARE_COVERAGE",
        ],
        [{
            "Id": "base-patient", "BIRTHDATE": "1980-01-01", "DEATHDATE": "",
            "SSN": "000-00-0000", "DRIVERS": "", "PASSPORT": "",
            "FIRST": "Synthetic", "LAST": "Person", "ADDRESS": "1 Test Road",
        }],
    )
    _write_csv(
        data / "conditions.csv",
        ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE"],
        [],
    )
    _write_csv(
        data / "medications.csv",
        ["START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION", "BASE_COST", "PAYER_COVERAGE", "DISPENSES", "TOTALCOST", "REASONCODE", "REASONDESCRIPTION"],
        [],
    )
    _write_csv(
        data / "observations.csv",
        ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
        [],
    )
    return data


def test_canary_passes_and_scans_pipeline_outputs(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLINVAULT_HMAC_KEY", "canary-test-key-" * 3)
    report = canary.run_privacy_canary(
        _input_folder(tmp_path),
        dt.date(2026, 12, 27),
    )

    assert report["passed"] is True
    assert report["canaries_scanned"] >= 7
    assert report["files_scanned"] >= 5
    assert report["database_text_columns_scanned"] > 0


def test_canary_fails_if_a_marker_is_written_to_database(
    tmp_path: Path,
    monkeypatch,
) -> None:
    data = _input_folder(tmp_path)

    def leaking_pipeline(input_dir: Path, output_dir: Path, as_of: dt.date) -> None:
        with (input_dir / "patients.csv").open(encoding="utf-8", newline="") as handle:
            marker = list(csv.DictReader(handle))[-1]["FIRST"]
        output_dir.mkdir()
        connection = duckdb.connect(str(output_dir / "clinvault.duckdb"))
        connection.execute("CREATE TABLE leaked_values (value VARCHAR)")
        connection.execute("INSERT INTO leaked_values VALUES (?)", [marker])
        connection.close()

    monkeypatch.setattr(canary, "run_pipeline", leaking_pipeline)
    with pytest.raises(canary.CanaryError, match="privacy canary found"):
        canary.run_privacy_canary(data, dt.date(2026, 12, 27))
