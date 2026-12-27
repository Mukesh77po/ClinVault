from __future__ import annotations

import datetime as dt
import hashlib
import hmac

import duckdb


MAX_SHIFT_DAYS = 3_650

# Anything not in this table is removed before the database is published.
OUTPUT_ALLOWLIST = {
    "patients": {
        "patient_id", "birth_date", "death_date", "same_key_conflict",
    },
    "conditions": {
        "patient_id", "encounter_id", "code", "start_date", "stop_date",
        "age_at_start", "age_at_stop", "after_death", "same_key_conflict",
    },
    "medications": {
        "patient_id", "encounter_id", "code", "start_date", "stop_date",
        "age_at_start", "age_at_stop", "ingredients_json", "unmapped_drug",
        "after_death", "same_key_conflict",
    },
    "observations": {
        "patient_id", "encounter_id", "code", "event_date", "value_number",
        "canonical_unit", "age_at_event", "after_death", "same_key_conflict",
    },
    "drug_ingredient": {"code", "ingredient"},
    "row_issues": {"file", "row_number", "rule_code", "pseudonymous_id"},
    "row_accounting": {"file", "input_rows", "accepted", "rejected", "removed"},
    "rule_counts": {"file", "rule_code", "rows_affected"},
    "unmapped_drugs": {"code", "rows_affected"},
}


def age_on(birth_date: dt.date, event_date: dt.date) -> int:
    """Completed years on the original, unshifted calendar dates."""
    years = event_date.year - birth_date.year
    before_birthday = (event_date.month, event_date.day) < (
        birth_date.month,
        birth_date.day,
    )
    return years - int(before_birthday)


def date_shift_days(patient_id: str, key: bytes) -> int:
    """A stable, patient-specific, non-zero shift between -10 and +10 years."""
    digest = hmac.new(
        key,
        b"date-shift:" + patient_id.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    offset = int.from_bytes(digest[:8], "big") % (2 * MAX_SHIFT_DAYS + 1)
    offset -= MAX_SHIFT_DAYS
    return offset or 1


def _shift_table_dates(connection: duckdb.DuckDBPyConnection, key: bytes) -> None:
    connection.execute("""
        CREATE TEMP TABLE patient_date_shifts (
            patient_id VARCHAR, shift_days INTEGER
        )
    """)
    patients = connection.execute("SELECT patient_id FROM patients").fetchall()
    shifts = [(patient_id, date_shift_days(patient_id, key)) for (patient_id,) in patients]
    if shifts:
        connection.executemany("INSERT INTO patient_date_shifts VALUES (?, ?)", shifts)

    date_columns = {
        "patients": ("birth_date", "death_date"),
        "conditions": ("start_date", "stop_date"),
        "medications": ("start_date", "stop_date"),
        "observations": ("event_date",),
    }
    for table, columns in date_columns.items():
        updates = ", ".join(
            f"{column} = CASE WHEN target.{column} IS NULL THEN NULL "
            f"ELSE target.{column} + shifts.shift_days END"
            for column in columns
        )
        connection.execute(f"""
            UPDATE {table} AS target
            SET {updates}
            FROM patient_date_shifts AS shifts
            WHERE target.patient_id = shifts.patient_id
        """)
    connection.execute("DROP TABLE patient_date_shifts")


def apply_output_allowlist(
    connection: duckdb.DuckDBPyConnection,
    key: bytes,
    *,
    shift_dates: bool,
) -> int:
    """Shift dates and drop all columns outside the explicit output allowlist."""
    if shift_dates:
        _shift_table_dates(connection, key)

    output_tables = {
        row[0]
        for row in connection.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'main' AND table_type = 'BASE TABLE'
        """).fetchall()
    }
    unlisted_tables = output_tables - OUTPUT_ALLOWLIST.keys()
    if unlisted_tables:
        raise RuntimeError(
            "output tables are missing an allowlist: " + ", ".join(sorted(unlisted_tables))
        )

    text_rows = connection.execute(
        "SELECT COUNT(*) FROM observations WHERE value_text IS NOT NULL"
    ).fetchone()[0]
    if text_rows:
        connection.execute(
            "INSERT INTO rule_counts VALUES (?, ?, ?)",
            ["observations.csv", "TEXT_RESULT_DROPPED_BY_ALLOWLIST", text_rows],
        )

    for table, allowed in OUTPUT_ALLOWLIST.items():
        columns = {
            row[1]
            for row in connection.execute(f"PRAGMA table_info('{table}')").fetchall()
        }
        missing = allowed - columns
        if missing:
            raise RuntimeError(
                f"{table} is missing allowlisted columns: {', '.join(sorted(missing))}"
            )
        for column in sorted(columns - allowed):
            connection.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    return text_rows
