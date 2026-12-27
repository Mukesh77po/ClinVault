from __future__ import annotations

import csv
import datetime as dt
import json
from pathlib import Path

from clinvault.verify import verify_research_result


def _write_csv(path: Path, headers: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _small_reusable_data(root: Path) -> Path:
    data = root / "different-patients"
    data.mkdir()
    patients = [
        {"Id": f"cohort-patient-{i:02}", "BIRTHDATE": "1970-06-15", "DEATHDATE": ""}
        for i in range(20)
    ]
    _write_csv(data / "patients.csv", ["Id", "BIRTHDATE", "DEATHDATE"], patients)

    conditions = [
        {
            "START": "2019-01-01",
            "STOP": "",
            "PATIENT": f"cohort-patient-{i:02}",
            "ENCOUNTER": f"condition-{i}",
            "CODE": "44054006",
        }
        for i in range(11)
    ]
    _write_csv(
        data / "conditions.csv",
        ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE"],
        conditions,
    )

    medications = [
        {
            "START": "2020-01-01T12:00:00Z",
            "STOP": "",
            "PATIENT": f"cohort-patient-{i:02}",
            "PAYER": "",
            "ENCOUNTER": f"med-{i}",
            "CODE": "860975",
            "DESCRIPTION": "synthetic metformin",
            "BASE_COST": "",
            "PAYER_COVERAGE": "",
            "DISPENSES": "",
            "TOTALCOST": "",
            "REASONCODE": "",
            "REASONDESCRIPTION": "",
        }
        for i in range(11)
    ]
    medication_headers = [
        "START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE",
        "DESCRIPTION", "BASE_COST", "PAYER_COVERAGE", "DISPENSES",
        "TOTALCOST", "REASONCODE", "REASONDESCRIPTION",
    ]
    _write_csv(data / "medications.csv", medication_headers, medications)

    observations = []
    for i in range(10):
        observations.append({
            "DATE": "2020-02-01T12:00:00Z",
            "PATIENT": f"cohort-patient-{i:02}",
            "ENCOUNTER": f"lab-{i}",
            "CODE": "4548-4",
            "DESCRIPTION": "",
            "VALUE": "100" if i == 9 else "6.1",
            "UNITS": "mmol/mol" if i == 9 else "%",
            "TYPE": "numeric",
        })
    # Same-day lab for the 11th patient must not qualify.
    observations.append({
        "DATE": "2020-01-01T12:00:00Z",
        "PATIENT": "cohort-patient-10",
        "ENCOUNTER": "lab-same-day",
        "CODE": "4548-4",
        "DESCRIPTION": "",
        "VALUE": "6.5",
        "UNITS": "%",
        "TYPE": "numeric",
    })
    _write_csv(
        data / "observations.csv",
        ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
        observations,
    )
    return data


def test_independent_python_matches_shifted_and_unshifted_engine(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("CLINVAULT_HMAC_KEY", "verify-test-key-" * 3)
    data = _small_reusable_data(tmp_path)
    output = tmp_path / "verification"

    report = verify_research_result(data, output, dt.date(2026, 12, 27))

    assert report["independent_python_matches_shifted_engine"] is True
    assert report["independent_python_matches_unshifted_engine"] is True
    assert report["answer_suppressed"] is False
    assert report["research_answer"] == 10
    written = json.loads((output / "verification.json").read_text(encoding="utf-8"))
    assert written == report
