from __future__ import annotations

import datetime as dt
from pathlib import Path

import duckdb
from fastapi.testclient import TestClient

from clinvault.api import create_app


def _query_database(path: Path) -> None:
    connection = duckdb.connect(str(path))
    connection.execute("""
        CREATE TABLE patients (
            patient_id VARCHAR, birth_date DATE, death_date DATE,
            same_key_conflict BOOLEAN
        )
    """)
    connection.execute("""
        CREATE TABLE conditions (
            patient_id VARCHAR, encounter_id VARCHAR, code VARCHAR,
            start_date DATE, stop_date DATE, age_at_start INTEGER,
            age_at_stop INTEGER, after_death BOOLEAN, same_key_conflict BOOLEAN
        )
    """)
    connection.execute("""
        CREATE TABLE medications (
            patient_id VARCHAR, encounter_id VARCHAR, code VARCHAR,
            start_date DATE, stop_date DATE, age_at_start INTEGER,
            age_at_stop INTEGER, ingredients_json VARCHAR, unmapped_drug BOOLEAN,
            after_death BOOLEAN, same_key_conflict BOOLEAN
        )
    """)
    connection.execute("""
        CREATE TABLE observations (
            patient_id VARCHAR, encounter_id VARCHAR, code VARCHAR,
            event_date DATE, value_number DOUBLE, canonical_unit VARCHAR,
            age_at_event INTEGER, after_death BOOLEAN, same_key_conflict BOOLEAN
        )
    """)
    connection.execute("CREATE TABLE drug_ingredient (code VARCHAR, ingredient VARCHAR)")
    connection.executemany(
        "INSERT INTO patients VALUES (?, ?, NULL, FALSE)",
        [(f"p{i:02}", dt.date(1970, 1, 1)) for i in range(21)],
    )
    conditions = []
    for i in range(12):
        conditions.append((f"p{i:02}", f"c{i}", "D2", dt.date(2019, 1, 1), None, 49, None, False, False))
    for i in range(12):
        conditions.append((f"p{i:02}", f"m{i}", "D_MOST", dt.date(2019, 1, 1), None, 49, None, False, False))
    for i in range(10):
        conditions.append((f"p{i:02}", f"ten{i}", "D_TEN", dt.date(2019, 1, 1), None, 49, None, False, False))
    for i in range(11):
        conditions.append((f"p{i:02}", f"eleven{i}", "D_ELEVEN", dt.date(2019, 1, 1), None, 49, None, False, False))
    conditions.append(("p20", "single", "D_SINGLE", dt.date(2019, 1, 1), None, 49, None, False, False))
    connection.executemany("INSERT INTO conditions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", conditions)

    medications = [
        (f"p{i:02}", f"rx{i}", "RX_MET", dt.date(2020, 1, 1), None, 18, None, '["metformin"]', False, False, False)
        for i in range(12)
    ]
    medications.append(
        ("p20", "rx-single", "RX_MET", dt.date(2020, 1, 1), None, 18, None, '["metformin"]', False, False, False)
    )
    connection.executemany(
        "INSERT INTO medications VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        medications,
    )
    connection.execute("INSERT INTO drug_ingredient VALUES ('RX_MET', 'metformin')")

    observations = [
        (f"p{i:02}", f"lab{i}", "4548-4", dt.date(2020, 2, 1), 6.0, "%", 18, False, False)
        for i in range(10)
    ]
    # A duplicate observation must not increase the distinct-patient count.
    observations.append(observations[0])
    # Same day as first drug: it must not satisfy after_first_drug.
    observations.append(("p10", "same-day", "4548-4", dt.date(2020, 1, 1), 6.4, "%", 18, False, False))
    # Strict greater-than: exactly 5.7 does not satisfy the lab filter.
    observations.append(("p11", "threshold", "4548-4", dt.date(2020, 2, 1), 5.7, "%", 18, False, False))
    observations.append(("p20", "lab-single", "4548-4", dt.date(2020, 2, 1), 6.2, "%", 18, False, False))
    connection.executemany(
        "INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        observations,
    )
    connection.close()


def test_research_cohort_is_counted_as_distinct_patients(tmp_path: Path) -> None:
    database = tmp_path / "query.duckdb"
    _query_database(database)
    client = TestClient(create_app(database))

    response = client.post(
        "/aggregate-count",
        json={
            "diagnosis_code": "D2",
            "drug_ingredient": "METFORMIN",
            "lab_code": "4548-4",
            "lab_value_gt": 5.7,
            "lab_unit": "%",
            "after_first_drug": True,
            "min_age_at_first_drug": 18,
        },
    )

    assert response.status_code == 200
    assert response.json() == {"count": 10}


def test_single_zero_and_complementary_counts_are_suppressed(tmp_path: Path) -> None:
    database = tmp_path / "query.duckdb"
    _query_database(database)
    client = TestClient(create_app(database))
    requests = [
        {"diagnosis_code": "D_SINGLE"},
        {"diagnosis_code": "NO_MATCH"},
        {"diagnosis_code": "D_MOST"},
    ]
    responses = [client.post("/aggregate-count", json=request) for request in requests]

    assert [response.status_code for response in responses] == [403, 403, 403]
    assert [response.json() for response in responses] == [
        {"detail": "Count suppressed for privacy."}
    ] * 3
    assert all("count" not in response.text for response in responses)


def test_overlapping_queries_that_differ_by_one_person_get_through(tmp_path: Path) -> None:
    database = tmp_path / "query.duckdb"
    _query_database(database)
    client = TestClient(create_app(database))

    ten = client.post("/aggregate-count", json={"diagnosis_code": "D_TEN"})
    eleven = client.post("/aggregate-count", json={"diagnosis_code": "D_ELEVEN"})

    assert ten.status_code == 200
    assert eleven.status_code == 200
    assert ten.json() == {"count": 10}
    assert eleven.json() == {"count": 11}


def test_filters_are_typed_allowlisted_and_errors_do_not_echo_values(tmp_path: Path) -> None:
    database = tmp_path / "query.duckdb"
    _query_database(database)
    client = TestClient(create_app(database))

    response = client.post(
        "/aggregate-count",
        json={"diagnosis_code": "Fake Name", "raw_sql": "SELECT * FROM patients"},
    )

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid input."}
    assert "Fake Name" not in response.text
    assert "SELECT * FROM patients" not in response.text

    injected = client.post(
        "/aggregate-count",
        json={"diagnosis_code": "' OR 1=1 --"},
    )
    assert injected.status_code == 403
    assert injected.json() == {"detail": "Count suppressed for privacy."}

    row_endpoint = client.get("/patients")
    assert row_endpoint.status_code == 404


def test_simple_research_page_uses_count_and_refusal_logic(tmp_path: Path) -> None:
    database = tmp_path / "query.duckdb"
    _query_database(database)
    client = TestClient(create_app(database))

    page = client.get("/")
    assert page.status_code == 200
    assert "<h1>ClinVault</h1>" in page.text
    assert "How many adults with type 2 diabetes" in page.text
    assert 'name="diagnosis_code"' in page.text
    assert 'name="drug_ingredient"' in page.text
    assert 'name="lab_code"' in page.text
    assert 'name="lab_value_gt"' in page.text
    assert 'name="min_age_at_first_drug"' in page.text
    assert "Count patients" in page.text
    assert "Reset to research question" in page.text
    assert "<script src=" not in page.text.lower()
    assert "src=" not in page.text.lower()
    assert "fonts.googleapis.com" not in page.text
    assert "grid-template-columns: 1fr" in page.text

    form = {
        "diagnosis_code": "D2",
        "drug_ingredient": "metformin",
        "lab_code": "4548-4",
        "lab_value_gt": "5.7",
        "min_age_at_first_drug": "18",
        "lab_unit": "%",
        "after_first_drug": "true",
    }
    counted = client.post("/research", data=form)
    assert counted.status_code == 200
    assert "<strong class='answer'>10</strong>" in counted.text

    form["diagnosis_code"] = "D_SINGLE"
    refused = client.post("/research", data=form)
    assert refused.status_code == 403
    assert "Refused: small group or complement is below 10." in refused.text
    assert "small group" in refused.text
    assert "p20" not in refused.text

    form["diagnosis_code"] = "D2"
    form["lab_value_gt"] = "not-a-number"
    invalid = client.post("/research", data=form)
    assert invalid.status_code == 422
    assert "Invalid input." in invalid.text

    unavailable = TestClient(create_app(tmp_path / "missing.duckdb"))
    form["lab_value_gt"] = "5.7"
    service_error = unavailable.post("/research", data=form)
    assert service_error.status_code == 503
    assert "Service unavailable." in service_error.text
    assert "Aggregate query unavailable" not in service_error.text
