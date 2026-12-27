from __future__ import annotations

import csv
import datetime as dt
import json
from pathlib import Path

import duckdb

from clinvault.pipeline import run_pipeline


def _write_csv(path: Path, headers: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _fixture_data(root: Path) -> Path:
    data = root / "data"
    data.mkdir()
    _write_csv(
        data / "patients.csv",
        ["Id", "BIRTHDATE", "DEATHDATE", "FIRST", "SSN"],
        [
            {"Id": "patient-a", "BIRTHDATE": "1980-06-01", "DEATHDATE": "", "FIRST": "Fake Name", "SSN": "111-22-3333"},
            {"Id": "patient-b", "BIRTHDATE": "2020-01-01", "DEATHDATE": "2024-01-01", "FIRST": "Other Fake", "SSN": "222-33-4444"},
        ],
    )
    _write_csv(
        data / "conditions.csv",
        ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"],
        [
            {"START": "2020-01-01", "STOP": "", "PATIENT": "patient-a", "ENCOUNTER": "enc-1", "CODE": "44054006", "DESCRIPTION": "Diabetes"},
            {"START": "1900-01-01", "STOP": "", "PATIENT": "patient-a", "ENCOUNTER": "enc-2", "CODE": "44054006", "DESCRIPTION": "Diabetes"},
            {"START": "2020-01-01", "STOP": "", "PATIENT": "unknown-a", "ENCOUNTER": "enc-3", "CODE": "44054006", "DESCRIPTION": "Diabetes"},
            {"START": "2020-01-01", "STOP": "", "PATIENT": "patient-a", "ENCOUNTER": "enc-1", "CODE": "44054006", "DESCRIPTION": "Different payload"},
            {"START": "2024-02-01", "STOP": "", "PATIENT": "patient-b", "ENCOUNTER": "enc-4", "CODE": "44054006", "DESCRIPTION": "After death"},
            {"START": "2027-01-01", "STOP": "", "PATIENT": "patient-a", "ENCOUNTER": "enc-5", "CODE": "44054006", "DESCRIPTION": "Future"},
        ],
    )
    _write_csv(
        data / "medications.csv",
        ["START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION", "BASE_COST", "PAYER_COVERAGE", "DISPENSES", "TOTALCOST", "REASONCODE", "REASONDESCRIPTION"],
        [
            {"START": "2020-01-02T23:30:00-05:00", "STOP": "", "PATIENT": "patient-a", "PAYER": "payer", "ENCOUNTER": "med-1", "CODE": "860975", "DESCRIPTION": "Metformin product", "BASE_COST": "1", "PAYER_COVERAGE": "0", "DISPENSES": "1", "TOTALCOST": "1", "REASONCODE": "", "REASONDESCRIPTION": ""},
            {"START": "2020-01-03T10:00:00Z", "STOP": "2020-01-02T10:00:00Z", "PATIENT": "patient-a", "PAYER": "payer", "ENCOUNTER": "med-2", "CODE": "860975", "DESCRIPTION": "Metformin product", "BASE_COST": "1", "PAYER_COVERAGE": "0", "DISPENSES": "1", "TOTALCOST": "1", "REASONCODE": "", "REASONDESCRIPTION": ""},
            {"START": "2020-01-02T10:00:00Z", "STOP": "", "PATIENT": "patient-a", "PAYER": "payer", "ENCOUNTER": "med-3", "CODE": "999999", "DESCRIPTION": "Unmapped synthetic drug", "BASE_COST": "1", "PAYER_COVERAGE": "0", "DISPENSES": "1", "TOTALCOST": "1", "REASONCODE": "", "REASONDESCRIPTION": ""},
        ],
    )
    observation = {
        "PATIENT": "patient-a", "ENCOUNTER": "lab-1", "CODE": "4548-4",
        "DESCRIPTION": "synthetic lab", "TYPE": "numeric",
    }
    _write_csv(
        data / "observations.csv",
        ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
        [
            {**observation, "DATE": "2020-01-04T00:30:00+14:00", "VALUE": "6.0", "UNITS": "%"},
            {**observation, "DATE": "2020-01-05T00:00:00Z", "VALUE": "100", "UNITS": "mmol/mol"},
            {**observation, "DATE": "2020-01-06T00:00:00Z", "VALUE": "6.2", "UNITS": "unknown-unit"},
            {**observation, "DATE": "2020-02-30T00:00:00Z", "VALUE": "6.2", "UNITS": "%"},
            {**observation, "DATE": "1979-01-01T00:00:00Z", "VALUE": "6.2", "UNITS": "%"},
            {**observation, "DATE": "2020-01-04T00:30:00+14:00", "VALUE": "6.0", "UNITS": "%"},
            {**observation, "DATE": "2020-01-07T00:00:00Z", "VALUE": "positive", "UNITS": "%"},
            {**observation, "DATE": "2020-01-08T00:00:00Z", "VALUE": "7.0", "UNITS": ""},
        ],
    )
    return data


def test_row_accounting_privacy_and_normalization(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLINVAULT_HMAC_KEY", "test-key-" * 8)
    data = _fixture_data(tmp_path)
    out = tmp_path / "out"

    summary = run_pipeline(data, out, dt.date(2026, 12, 27))

    assert summary["totals"]["input"] == (
        summary["totals"]["accepted"]
        + summary["totals"]["rejected"]
        + summary["totals"]["removed"]
    )
    assert summary["files"]["observations.csv"] == {
        "input": 8, "accepted": 3, "rejected": 4, "removed": 1,
    }
    assert summary["files"]["conditions.csv"] == {
        "input": 6, "accepted": 3, "rejected": 3, "removed": 0,
    }
    assert summary["files"]["patients.csv"] == {
        "input": 2, "accepted": 2, "rejected": 0, "removed": 0,
    }
    assert summary["files"]["medications.csv"] == {
        "input": 3, "accepted": 2, "rejected": 1, "removed": 0,
    }

    con = duckdb.connect(str(out / "clinvault.duckdb"), read_only=True)
    hba1c = con.execute(
        "SELECT value_number, canonical_unit FROM observations ORDER BY event_date"
    ).fetchall()
    assert hba1c[0] == (6.0, "%")
    assert abs(hba1c[1][0] - (100 * 0.09148 + 2.152)) < 1e-9
    assert hba1c[1][1] == "%"
    assert any(row[0] is None for row in hba1c)  # legitimate text value
    assert con.execute("SELECT COUNT(*) FROM medications WHERE unmapped_drug").fetchone()[0] == 1
    assert con.execute(
        "SELECT ingredient FROM drug_ingredient WHERE code = '1043400' ORDER BY ingredient"
    ).fetchall() == [
        ("acetaminophen",),
        ("dextromethorphan hydrobromide",),
        ("doxylamine succinate",),
    ]
    assert con.execute("SELECT COUNT(*) FROM conditions WHERE same_key_conflict").fetchone()[0] == 2
    assert con.execute("SELECT COUNT(*) FROM conditions WHERE after_death").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM patients WHERE patient_id LIKE 'p_%'").fetchone()[0] == 2
    observation_columns = {
        row[1] for row in con.execute("PRAGMA table_info('observations')").fetchall()
    }
    assert "value_text" not in observation_columns
    assert summary["date_shifted"] is True
    assert summary["text_result_rows_dropped_by_allowlist"] == 1
    con.close()

    log_text = (out / "row_issues.csv").read_text(encoding="utf-8")
    assert "patient-a" not in log_text
    assert "unknown-a" not in log_text
    assert "Fake Name" not in log_text
    assert "111-22-3333" not in log_text
    issue_headers = next(csv.reader((out / "row_issues.csv").open(encoding="utf-8")))
    assert issue_headers == ["file", "row_number", "rule_code", "pseudonymous_id"]
    database_bytes = (out / "clinvault.duckdb").read_bytes()
    assert b"patient-a" not in database_bytes
    assert b"Fake Name" not in database_bytes
    report = json.loads((out / "run_summary.json").read_text(encoding="utf-8"))
    assert report["totals"] == summary["totals"]

    second_out = tmp_path / "second-out"
    run_pipeline(data, second_out, dt.date(2026, 12, 27))
    first_con = duckdb.connect(str(out / "clinvault.duckdb"), read_only=True)
    second_con = duckdb.connect(str(second_out / "clinvault.duckdb"), read_only=True)
    first_id = first_con.execute("SELECT patient_id FROM patients ORDER BY birth_date LIMIT 1").fetchone()[0]
    second_id = second_con.execute("SELECT patient_id FROM patients ORDER BY birth_date LIMIT 1").fetchone()[0]
    assert first_id == second_id
    first_con.close()
    second_con.close()


def test_timestamp_uses_written_calendar_date() -> None:
    from clinvault.pipeline import _date_as_written

    assert _date_as_written("2020-01-04T00:30:00+14:00") == dt.date(2020, 1, 4)


def test_age_uses_original_dates_across_leap_day_shift(tmp_path: Path, monkeypatch) -> None:
    from clinvault import privacy

    monkeypatch.setenv("CLINVAULT_HMAC_KEY", "test-key-" * 8)
    monkeypatch.setattr(privacy, "date_shift_days", lambda patient_id, key: 1)
    data = tmp_path / "data"
    data.mkdir()
    _write_csv(
        data / "patients.csv",
        ["Id", "BIRTHDATE", "DEATHDATE"],
        [{"Id": "leap-patient", "BIRTHDATE": "2000-02-29", "DEATHDATE": "2025-03-01"}],
    )
    _write_csv(
        data / "conditions.csv",
        ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE"],
        [{
            "START": "2020-01-01", "STOP": "2020-02-01",
            "PATIENT": "leap-patient", "ENCOUNTER": "condition-1", "CODE": "44054006",
        }],
    )
    _write_csv(
        data / "medications.csv",
        ["START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION", "BASE_COST", "PAYER_COVERAGE", "DISPENSES", "TOTALCOST", "REASONCODE", "REASONDESCRIPTION"],
        [{
            "START": "2021-02-28T12:00:00Z", "STOP": "2021-03-02T12:00:00Z",
            "PATIENT": "leap-patient", "PAYER": "", "ENCOUNTER": "leap-enc",
            "CODE": "860975", "DESCRIPTION": "Metformin", "BASE_COST": "",
            "PAYER_COVERAGE": "", "DISPENSES": "", "TOTALCOST": "",
            "REASONCODE": "", "REASONDESCRIPTION": "",
        }],
    )
    _write_csv(
        data / "observations.csv",
        ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
        [{
            "DATE": "2021-03-03T12:00:00Z", "PATIENT": "leap-patient",
            "ENCOUNTER": "lab-1", "CODE": "4548-4", "DESCRIPTION": "",
            "VALUE": "6.1", "UNITS": "%", "TYPE": "numeric",
        }],
    )

    out = tmp_path / "out"
    run_pipeline(data, out, dt.date(2026, 12, 27))

    con = duckdb.connect(str(out / "clinvault.duckdb"), read_only=True)
    birth, death = con.execute("SELECT birth_date, death_date FROM patients").fetchone()
    shifted_start, shifted_stop, stored_age, stop_age = con.execute(
        "SELECT start_date, stop_date, age_at_start, age_at_stop FROM medications"
    ).fetchone()
    condition_dates = con.execute(
        "SELECT start_date, stop_date FROM conditions"
    ).fetchone()
    observation_date, observation_age = con.execute(
        "SELECT event_date, age_at_event FROM observations"
    ).fetchone()
    con.close()
    assert birth == dt.date(2000, 3, 1)
    assert death == dt.date(2025, 3, 2)
    assert shifted_start == dt.date(2021, 3, 1)
    assert shifted_stop == dt.date(2021, 3, 3)
    assert stored_age == 20
    assert stop_age == 21
    assert condition_dates == (dt.date(2020, 1, 2), dt.date(2020, 2, 2))
    assert observation_date == dt.date(2021, 3, 4)
    assert observation_age == 21
    assert privacy.age_on(birth, shifted_start) == 21

    unshifted_out = tmp_path / "unshifted-out"
    run_pipeline(data, unshifted_out, dt.date(2026, 12, 27), shift_dates=False)
    con = duckdb.connect(str(unshifted_out / "clinvault.duckdb"), read_only=True)
    original_birth = con.execute("SELECT birth_date FROM patients").fetchone()[0]
    original_start, original_age = con.execute(
        "SELECT start_date, age_at_start FROM medications"
    ).fetchone()
    con.close()
    assert original_birth == dt.date(2000, 2, 29)
    assert original_start == dt.date(2021, 2, 28)
    assert original_age == 20


def test_patient_date_shift_is_stable_and_nonzero() -> None:
    from clinvault.privacy import date_shift_days

    key = b"stable-test-key" * 3
    shift = date_shift_days("p_test_patient", key)
    assert shift != 0
    assert shift == date_shift_days("p_test_patient", key)
