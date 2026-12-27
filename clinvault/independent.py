"""Plain-Python computation of the research question from the raw CSV files."""

from __future__ import annotations

import csv
import datetime as dt
import math
import re
from collections import defaultdict
from pathlib import Path


def _written_date(value: str | None) -> dt.date | None:
    """Parse a written calendar date without converting timestamp time zones."""
    if not value:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return dt.date.fromisoformat(value)
        if len(value) > 10 and value[10] == "T":
            dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt.date.fromisoformat(value[:10])
    except ValueError:
        return None
    return None


def _completed_years(birth: dt.date, event: dt.date) -> int:
    years = event.year - birth.year
    if (event.month, event.day) < (birth.month, birth.day):
        years -= 1
    return years


def _metformin_codes() -> set[str]:
    mapping = Path(__file__).with_name("drug_ingredient.csv")
    result: set[str] = set()
    with mapping.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["INGREDIENT"].casefold() == "metformin":
                result.add(row["CODE"])
    return result


def count_research_question(data_dir: Path, as_of: dt.date) -> tuple[int, int]:
    """Return (distinct qualifying patients, valid patient denominator)."""
    data_dir = Path(data_dir)
    patients: dict[str, tuple[dt.date, dt.date | None]] = {}
    with (data_dir / "patients.csv").open(
        encoding="utf-8-sig",
        newline="",
    ) as handle:
        for row in csv.DictReader(handle):
            patient_id = row.get("Id", "")
            birth = _written_date(row.get("BIRTHDATE"))
            death_value = row.get("DEATHDATE", "")
            death = _written_date(death_value) if death_value else None
            if (
                not patient_id
                or birth is None
                or (death_value and death is None)
                or birth > as_of
                or (death is not None and death > as_of)
                or (death is not None and death < birth)
            ):
                continue
            patients.setdefault(patient_id, (birth, death))

    diabetes: set[str] = set()
    with (data_dir / "conditions.csv").open(
        encoding="utf-8-sig",
        newline="",
    ) as handle:
        for row in csv.DictReader(handle):
            patient_id = row.get("PATIENT", "")
            patient = patients.get(patient_id)
            if patient is None or row.get("CODE") != "44054006":
                continue
            start = _written_date(row.get("START"))
            stop_value = row.get("STOP", "")
            stop = _written_date(stop_value) if stop_value else None
            birth = patient[0]
            if (
                start is None
                or (stop_value and stop is None)
                or start > as_of
                or (stop is not None and stop > as_of)
                or start < birth
                or (stop is not None and stop < start)
            ):
                continue
            diabetes.add(patient_id)

    first_metformin: dict[str, tuple[dt.date, int]] = {}
    metformin_codes = _metformin_codes()
    with (data_dir / "medications.csv").open(
        encoding="utf-8-sig",
        newline="",
    ) as handle:
        for row in csv.DictReader(handle):
            patient_id = row.get("PATIENT", "")
            patient = patients.get(patient_id)
            if patient is None or row.get("CODE") not in metformin_codes:
                continue
            start = _written_date(row.get("START"))
            stop_value = row.get("STOP", "")
            stop = _written_date(stop_value) if stop_value else None
            birth = patient[0]
            if (
                start is None
                or (stop_value and stop is None)
                or start > as_of
                or (stop is not None and stop > as_of)
                or start < birth
                or (stop is not None and stop < start)
            ):
                continue
            age = _completed_years(birth, start)
            previous = first_metformin.get(patient_id)
            if previous is None or start < previous[0]:
                first_metformin[patient_id] = (start, age)

    qualifying_labs: set[str] = set()
    with (data_dir / "observations.csv").open(
        encoding="utf-8-sig",
        newline="",
    ) as handle:
        for row in csv.DictReader(handle):
            patient_id = row.get("PATIENT", "")
            patient = patients.get(patient_id)
            first = first_metformin.get(patient_id)
            if (
                patient is None
                or first is None
                or patient_id not in diabetes
                or first[1] < 18
                or row.get("CODE") != "4548-4"
            ):
                continue
            event_date = _written_date(row.get("DATE"))
            if (
                event_date is None
                or event_date > as_of
                or event_date < patient[0]
                or event_date <= first[0]
            ):
                continue
            value = row.get("VALUE", "")
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(numeric):
                continue
            unit = row.get("UNITS", "")
            if unit == "mmol/mol":
                numeric = numeric * 0.09148 + 2.152
            elif unit != "%":
                continue
            if numeric > 5.7:
                qualifying_labs.add(patient_id)

    cohort = diabetes & first_metformin.keys() & qualifying_labs
    adults_at_first_use = {
        patient_id for patient_id, (_, age) in first_metformin.items() if age >= 18
    }
    return len(cohort & adults_at_first_use), len(patients)
