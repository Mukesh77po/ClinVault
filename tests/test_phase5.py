from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

import duckdb

from clinvault.pipeline import run_pipeline


def _write_csv(path: Path, headers: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def test_bad_rows_get_safe_rule_responses(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLINVAULT_HMAC_KEY", "phase-five-test-key-" * 3)
    data = tmp_path / "data"
    data.mkdir()
    _write_csv(
        data / "patients.csv",
        ["Id", "BIRTHDATE", "DEATHDATE"],
        [{"Id": "synthetic-person-secret", "BIRTHDATE": "1980-01-01", "DEATHDATE": ""}],
    )
    _write_csv(
        data / "conditions.csv",
        ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE"],
        [
            {"START": "2020-02-30", "STOP": "", "PATIENT": "synthetic-person-secret", "ENCOUNTER": "c1", "CODE": "D"},
            {"START": "1979-12-31", "STOP": "", "PATIENT": "synthetic-person-secret", "ENCOUNTER": "c2", "CODE": "D"},
            {"START": "2020-01-01", "STOP": "", "PATIENT": "unknown-person-secret", "ENCOUNTER": "c3", "CODE": "D"},
        ],
    )
    _write_csv(
        data / "medications.csv",
        ["START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION", "BASE_COST", "PAYER_COVERAGE", "DISPENSES", "TOTALCOST", "REASONCODE", "REASONDESCRIPTION"],
        [],
    )
    _write_csv(
        data / "observations.csv",
        ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
        [
            {"DATE": "2021-01-01T00:00:00Z", "PATIENT": "synthetic-person-secret", "ENCOUNTER": "o1", "CODE": "4548-4", "DESCRIPTION": "synthetic lab", "VALUE": "100", "UNITS": "mmol/mol", "TYPE": "numeric"},
            {"DATE": "2021-01-02T00:00:00Z", "PATIENT": "synthetic-person-secret", "ENCOUNTER": "o2", "CODE": "4548-4", "DESCRIPTION": "synthetic lab", "VALUE": "6.1", "UNITS": "not-a-unit", "TYPE": "numeric"},
        ],
    )

    out = tmp_path / "out"
    summary = run_pipeline(data, out, dt.date(2026, 12, 27))

    connection = duckdb.connect(str(out / "clinvault.duckdb"), read_only=True)
    converted = connection.execute(
        "SELECT value_number, canonical_unit FROM observations"
    ).fetchone()
    connection.close()
    assert abs(converted[0] - (100 * 0.09148 + 2.152)) < 1e-9
    assert converted[1] == "%"

    with (out / "row_issues.csv").open(encoding="utf-8", newline="") as handle:
        issues = list(csv.DictReader(handle))
    rules = {row["rule_code"] for row in issues}
    assert {
        "INVALID_DATE",
        "EVENT_BEFORE_BIRTH",
        "UNKNOWN_OR_MISSING_PATIENT",
        "UNKNOWN_UNIT",
    } <= rules
    assert summary["files"]["conditions.csv"]["rejected"] == 3
    assert summary["files"]["observations.csv"]["accepted"] == 1
    assert summary["files"]["observations.csv"]["rejected"] == 1
    assert all(row["pseudonymous_id"].startswith("p_") for row in issues)
    issue_text = (out / "row_issues.csv").read_text(encoding="utf-8")
    assert "synthetic-person-secret" not in issue_text
    assert "unknown-person-secret" not in issue_text
