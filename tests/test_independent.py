from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

from clinvault.independent import count_research_question


def _write_csv(path: Path, headers: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _raw_folder(
    root: Path,
    patient_id: str,
    *,
    condition_patient: str | None = None,
    medication_patient: str | None = None,
    observation_patient: str | None = None,
    med_start: str = "2020-01-01T12:00:00Z",
    observation_date: str = "2020-02-01T12:00:00Z",
    value: str = "6.1",
    unit: str = "%",
) -> Path:
    data = root / "raw"
    data.mkdir()
    _write_csv(
        data / "patients.csv",
        ["Id", "BIRTHDATE", "DEATHDATE"],
        [{"Id": patient_id, "BIRTHDATE": "1980-01-01", "DEATHDATE": ""}],
    )
    _write_csv(
        data / "conditions.csv",
        ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE"],
        [{
            "START": "2010-01-01",
            "STOP": "",
            "PATIENT": condition_patient or patient_id,
            "ENCOUNTER": "condition-1",
            "CODE": "44054006",
        }],
    )
    _write_csv(
        data / "medications.csv",
        ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"],
        [{
            "START": med_start,
            "STOP": "",
            "PATIENT": medication_patient or patient_id,
            "ENCOUNTER": "med-1",
            "CODE": "arbitrary-product-code",
            "DESCRIPTION": "Sitagliptin 50 MG / metformin hydrochloride 500 MG Oral Tablet",
        }],
    )
    _write_csv(
        data / "observations.csv",
        ["DATE", "PATIENT", "ENCOUNTER", "CODE", "VALUE", "UNITS"],
        [{
            "DATE": observation_date,
            "PATIENT": observation_patient or patient_id,
            "ENCOUNTER": "lab-1",
            "CODE": "4548-4",
            "VALUE": value,
            "UNITS": unit,
        }],
    )
    return data


def test_raw_description_finds_metformin_in_combination_product(tmp_path: Path) -> None:
    data = _raw_folder(tmp_path, "combo-patient")

    # One adult has diabetes, a combination product containing metformin,
    # and a later HbA1c above 5.7%; the hand-worked answer is 1 of 1.
    assert count_research_question(data, dt.date(2026, 12, 27)) == (1, 1)


def test_hba1c_mmol_per_mol_uses_explicit_conversion(tmp_path: Path) -> None:
    data = _raw_folder(
        tmp_path,
        "unit-patient",
        value="100",
        unit="mmol/mol",
    )

    # 100 * 0.09148 + 2.152 = 11.3%, so the one patient qualifies.
    assert count_research_question(data, dt.date(2026, 12, 27)) == (1, 1)


def test_impossible_observation_date_is_not_counted(tmp_path: Path) -> None:
    data = _raw_folder(
        tmp_path,
        "invalid-date-patient",
        observation_date="2020-02-30T12:00:00Z",
    )

    # The only HbA1c date is impossible, leaving no qualifying lab.
    assert count_research_question(data, dt.date(2026, 12, 27)) == (0, 1)


def test_unknown_patient_events_do_not_join_to_a_known_patient(tmp_path: Path) -> None:
    data = _raw_folder(
        tmp_path,
        "known-patient",
        condition_patient="orphan-condition",
        medication_patient="orphan-medication",
        observation_patient="orphan-observation",
    )

    # All three clinical rows are orphans; none can qualify the known patient.
    assert count_research_question(data, dt.date(2026, 12, 27)) == (0, 1)


def test_as_of_excludes_future_observation_then_includes_it(tmp_path: Path) -> None:
    data = _raw_folder(
        tmp_path,
        "as-of-patient",
        observation_date="2021-02-01T12:00:00Z",
    )

    # Before the lab date the answer is 0; after it, the hand-worked answer is 1.
    assert count_research_question(data, dt.date(2021, 1, 31)) == (0, 1)
    assert count_research_question(data, dt.date(2021, 2, 2)) == (1, 1)
