from __future__ import annotations

import csv
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

import duckdb

from .privacy import age_on, apply_output_allowlist


FILES = ("patients.csv", "conditions.csv", "medications.csv", "observations.csv")
REQUIRED_COLUMNS = {
    "patients.csv": {"Id", "BIRTHDATE", "DEATHDATE"},
    "conditions.csv": {"START", "STOP", "PATIENT", "ENCOUNTER", "CODE"},
    "medications.csv": {"START", "STOP", "PATIENT", "ENCOUNTER", "CODE"},
    "observations.csv": {"DATE", "PATIENT", "ENCOUNTER", "CODE", "VALUE", "UNITS"},
}
TABLES = {
    "patients.csv": "patients",
    "conditions.csv": "conditions",
    "medications.csv": "medications",
    "observations.csv": "observations",
}
BATCH_SIZE = 5_000


class InputError(ValueError):
    """A safe-to-display error that contains no source-row values."""


def _date_as_written(value: str | None) -> dt.date | None:
    """Read an ISO date or timestamp using its written calendar date, not UTC."""
    if value is None or value == "":
        return None
    if len(value) < 10:
        raise ValueError("invalid date")
    try:
        day = dt.date.fromisoformat(value[:10])
    except ValueError as exc:
        raise ValueError("invalid date") from exc
    if len(value) > 10:
        if value[10] != "T":
            raise ValueError("invalid timestamp")
        try:
            dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("invalid timestamp") from exc
    return day


def _key_bytes(out_dir: Path) -> bytes:
    env_key = os.environ.get("CLINVAULT_HMAC_KEY")
    if env_key:
        if len(env_key.encode("utf-8")) < 32:
            raise InputError("environment pseudonym key must contain at least 32 bytes")
        return env_key.encode("utf-8")
    key_path = out_dir / ".clinvault.key"
    if key_path.exists():
        key = key_path.read_bytes()
        if len(key) < 32:
            raise InputError("local pseudonym key is invalid")
        return key
    key = secrets.token_bytes(32)
    key_path.write_bytes(key)
    return key


def _pseudonym(key: bytes, namespace: str, raw_id: str) -> str:
    message = f"{namespace}:{raw_id}".encode("utf-8")
    digest = hmac.new(key, message, hashlib.sha256).hexdigest()
    return f"{namespace[0]}_{digest}"


def _signature(key: bytes, row: dict[str, str], *, omit: Iterable[str] = ()) -> str:
    excluded = set(omit)
    payload = json.dumps(
        sorted((name, value) for name, value in row.items() if name not in excluded),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(key, b"row-signature:" + payload, hashlib.sha256).hexdigest()


def _load_ingredients() -> dict[str, list[str]]:
    mapping: dict[str, list[str]] = defaultdict(list)
    path = Path(__file__).with_name("drug_ingredient.csv")
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            code = row["CODE"].strip()
            ingredient = row["INGREDIENT"].strip().casefold()
            if code and ingredient and ingredient not in mapping[code]:
                mapping[code].append(ingredient)
    return dict(mapping)


def _load_units() -> dict[tuple[str, str], tuple[str, str, float, float]]:
    """Return (code, source unit) -> (canonical unit, mode, factor, offset)."""
    mapping: dict[tuple[str, str], tuple[str, str, float, float]] = {}
    path = Path(__file__).with_name("unit_conversion.csv")
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            source_unit = row["SOURCE_UNIT"]
            mapping[(row["CODE"], source_unit)] = (
                row["CANONICAL_UNIT"],
                row["MODE"],
                float(row["FACTOR"] or 1),
                float(row["OFFSET"] or 0),
            )
    return mapping


def _create_tables(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute("""
        CREATE TABLE patients (
            patient_id VARCHAR, birth_date DATE, death_date DATE,
            same_key_conflict BOOLEAN DEFAULT FALSE, payload_sig VARCHAR
        )
    """)
    connection.execute("""
        CREATE TABLE conditions (
            patient_id VARCHAR, encounter_id VARCHAR, code VARCHAR,
            start_date DATE, stop_date DATE, age_at_start INTEGER,
            age_at_stop INTEGER, after_death BOOLEAN,
            same_key_conflict BOOLEAN DEFAULT FALSE, payload_sig VARCHAR
        )
    """)
    connection.execute("""
        CREATE TABLE medications (
            patient_id VARCHAR, encounter_id VARCHAR, code VARCHAR,
            start_date DATE, stop_date DATE, age_at_start INTEGER,
            age_at_stop INTEGER, ingredients_json VARCHAR,
            unmapped_drug BOOLEAN, after_death BOOLEAN,
            same_key_conflict BOOLEAN DEFAULT FALSE, payload_sig VARCHAR
        )
    """)
    connection.execute("""
        CREATE TABLE observations (
            patient_id VARCHAR, encounter_id VARCHAR, code VARCHAR,
            event_date DATE, value_number DOUBLE, value_text VARCHAR,
            canonical_unit VARCHAR, age_at_event INTEGER, after_death BOOLEAN,
            same_key_conflict BOOLEAN DEFAULT FALSE, payload_sig VARCHAR
        )
    """)
    connection.execute("""
        CREATE TABLE drug_ingredient (code VARCHAR, ingredient VARCHAR)
    """)
    connection.execute("""
        CREATE TABLE row_issues (
            file VARCHAR, row_number BIGINT, rule_code VARCHAR, pseudonymous_id VARCHAR
        )
    """)
    connection.execute("""
        CREATE TABLE row_accounting (
            file VARCHAR, input_rows BIGINT, accepted BIGINT, rejected BIGINT, removed BIGINT
        )
    """)
    connection.execute("""
        CREATE TABLE rule_counts (file VARCHAR, rule_code VARCHAR, rows_affected BIGINT)
    """)
    connection.execute("""
        CREATE TABLE unmapped_drugs (code VARCHAR, rows_affected BIGINT)
    """)


def _read_rows(path: Path, file_name: str):
    try:
        handle = path.open(encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise InputError(f"cannot open required input file: {file_name}") from exc
    return handle


def _insert_many(connection: duckdb.DuckDBPyConnection, sql: str, rows: list[tuple]) -> None:
    if rows:
        connection.executemany(sql, rows)
        rows.clear()


def _write_csv(connection: duckdb.DuckDBPyConnection, query: str, target: Path, headers: list[str]) -> None:
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        cursor = connection.execute(query)
        while batch := cursor.fetchmany(BATCH_SIZE):
            writer.writerows(batch)


def _validate_headers(reader: csv.DictReader, filename: str) -> None:
    found = set(reader.fieldnames or [])
    missing = REQUIRED_COLUMNS[filename] - found
    if missing:
        # Column names are schema metadata; source values are never included.
        raise InputError(f"{filename} is missing required columns: {', '.join(sorted(missing))}")


def _set_conflict_flags(connection: duckdb.DuckDBPyConnection) -> dict[str, int]:
    specs = {
        "patients": ("patient_id",),
        "conditions": ("patient_id", "encounter_id", "code", "start_date"),
        "medications": ("patient_id", "encounter_id", "code", "start_date"),
        "observations": ("patient_id", "encounter_id", "code", "event_date"),
    }
    counts: dict[str, int] = {}
    for table, key_columns in specs.items():
        keys = ", ".join(key_columns)
        connection.execute(f"""
            UPDATE {table} AS target
            SET same_key_conflict = TRUE
            FROM (
                SELECT {keys}
                FROM {table}
                GROUP BY {keys}
                HAVING COUNT(DISTINCT payload_sig) > 1
            ) AS conflicts
            WHERE {" AND ".join(f"target.{column} = conflicts.{column}" for column in key_columns)}
        """)
        count = connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE same_key_conflict"
        ).fetchone()[0]
        counts[table] = count
        if count:
            connection.execute(
                "INSERT INTO rule_counts VALUES (?, ?, ?)",
                [f"{table}.csv", "SAME_KEY_CONFLICT_FLAGGED", count],
            )
    return counts


def run_pipeline(
    data_dir: Path,
    out_dir: Path,
    as_of: dt.date,
    *,
    shift_dates: bool = True,
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    if not data_dir.is_dir():
        raise InputError("data path must be a folder")
    missing_files = [name for name in FILES if not (data_dir / name).is_file()]
    if missing_files:
        raise InputError(f"data folder is missing required files: {', '.join(missing_files)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "clinvault.duckdb"
    if db_path.exists():
        raise InputError("output database already exists; choose an empty output folder")

    key = _key_bytes(out_dir)
    ingredients = _load_ingredients()
    unit_map = _load_units()
    connection = duckdb.connect(str(db_path))
    _create_tables(connection)
    connection.execute("BEGIN TRANSACTION")
    connection.executemany(
        "INSERT INTO drug_ingredient VALUES (?, ?)",
        [(code, ingredient) for code, values in ingredients.items() for ingredient in values],
    )

    patient_meta: dict[str, tuple[str, dt.date, dt.date | None]] = {}
    all_rule_counts: Counter[tuple[str, str]] = Counter()
    issue_batch: list[tuple] = []

    def issue(file_name: str, row_number: int, rule: str, patient_raw: str) -> None:
        issue_batch.append((
            file_name,
            row_number,
            rule,
            _pseudonym(key, "patient", patient_raw),
        ))
        all_rule_counts[(file_name, rule)] += 1
        if len(issue_batch) >= BATCH_SIZE:
            _insert_many(
                connection,
                "INSERT INTO row_issues VALUES (?, ?, ?, ?)",
                issue_batch,
            )

    for filename in FILES:
        path = data_dir / filename
        table = TABLES[filename]
        raw_seen: set[bytes] = set()
        disposition = Counter()
        input_rows = 0
        stage_handle = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            suffix=".stage.csv",
            dir=out_dir,
            delete=False,
        )
        stage_path = Path(stage_handle.name)
        stage_writer = csv.writer(stage_handle)

        with _read_rows(path, filename) as handle:
            reader = csv.DictReader(handle)
            _validate_headers(reader, filename)
            batch: list[tuple] = []
            for row_number, raw in enumerate(reader, start=2):
                input_rows += 1
                if None in raw:
                    source_id = raw.get("Id", raw.get("PATIENT", "")) or ""
                    disposition["rejected"] += 1
                    issue(filename, row_number, "MALFORMED_ROW", source_id)
                    continue
                row = {name: (value or "") for name, value in raw.items() if name is not None}
                patient_raw = row.get("Id", row.get("PATIENT", ""))
                exact_hash = hashlib.sha256(
                    json.dumps(sorted(row.items()), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                ).digest()
                if exact_hash in raw_seen:
                    disposition["removed"] += 1
                    issue(filename, row_number, "EXACT_DUPLICATE_REMOVED", patient_raw)
                    continue
                raw_seen.add(exact_hash)

                if filename == "patients.csv":
                    source_id = row.get("Id", "")
                    patient_id = _pseudonym(key, "patient", source_id)
                    if not source_id:
                        disposition["rejected"] += 1
                        issue(filename, row_number, "MISSING_PATIENT_ID", source_id)
                        continue
                    try:
                        birth = _date_as_written(row.get("BIRTHDATE"))
                        death = _date_as_written(row.get("DEATHDATE"))
                    except ValueError:
                        disposition["rejected"] += 1
                        issue(filename, row_number, "INVALID_PATIENT_DATE", source_id)
                        continue
                    if birth is None:
                        disposition["rejected"] += 1
                        issue(filename, row_number, "MISSING_BIRTH_DATE", source_id)
                        continue
                    if death is not None and death < birth:
                        disposition["rejected"] += 1
                        issue(filename, row_number, "DEATH_BEFORE_BIRTH", source_id)
                        continue
                    if birth > as_of or (death is not None and death > as_of):
                        disposition["rejected"] += 1
                        issue(filename, row_number, "FUTURE_PATIENT_DATE", source_id)
                        continue
                    payload_sig = _signature(key, row, omit={"Id"})
                    batch.append((patient_id, birth, death, False, payload_sig))
                    patient_meta.setdefault(source_id, (patient_id, birth, death))
                    disposition["accepted"] += 1

                else:
                    source_id = row.get("PATIENT", "")
                    if not source_id or source_id not in patient_meta:
                        disposition["rejected"] += 1
                        issue(filename, row_number, "UNKNOWN_OR_MISSING_PATIENT", source_id)
                        continue
                    patient_id, birth, death = patient_meta[source_id]
                    if filename == "observations.csv":
                        date_value = row.get("DATE", "")
                        date_field = "DATE"
                    else:
                        date_value = row.get("START", "")
                        date_field = "START"
                    try:
                        event_date = _date_as_written(date_value)
                        stop_date = _date_as_written(row.get("STOP")) if "STOP" in row else None
                    except ValueError:
                        disposition["rejected"] += 1
                        issue(filename, row_number, "INVALID_DATE", source_id)
                        continue
                    if event_date is None:
                        disposition["rejected"] += 1
                        issue(filename, row_number, f"MISSING_{date_field}", source_id)
                        continue
                    if event_date > as_of or (stop_date is not None and stop_date > as_of):
                        disposition["rejected"] += 1
                        issue(filename, row_number, "FUTURE_DATE", source_id)
                        continue
                    if event_date < birth:
                        disposition["rejected"] += 1
                        issue(filename, row_number, "EVENT_BEFORE_BIRTH", source_id)
                        continue
                    if stop_date is not None and stop_date < event_date:
                        disposition["rejected"] += 1
                        issue(filename, row_number, "STOP_BEFORE_START", source_id)
                        continue
                    if not row.get("CODE", ""):
                        disposition["rejected"] += 1
                        issue(filename, row_number, "MISSING_CODE", source_id)
                        continue

                    after_death = death is not None and event_date > death
                    age_at_event = age_on(birth, event_date)
                    age_at_stop = age_on(birth, stop_date) if stop_date is not None else None
                    if after_death:
                        all_rule_counts[(filename, "EVENT_AFTER_DEATH_FLAGGED")] += 1
                    encounter_id = _pseudonym(key, "encounter", row.get("ENCOUNTER", ""))
                    payload_sig = _signature(key, row)
                    code = row["CODE"]

                    if filename == "conditions.csv":
                        batch.append((
                            patient_id, encounter_id, code, event_date, stop_date,
                            age_at_event, age_at_stop, after_death, False, payload_sig,
                        ))
                    elif filename == "medications.csv":
                        mapped = ingredients.get(code, [])
                        if not mapped:
                            all_rule_counts[(filename, "UNMAPPED_DRUG_FLAGGED")] += 1
                        batch.append((
                            patient_id, encounter_id, code, event_date, stop_date,
                            age_at_event, age_at_stop,
                            json.dumps(mapped, separators=(",", ":")), not bool(mapped),
                            after_death, False, payload_sig,
                        ))
                    else:
                        value = row.get("VALUE", "")
                        if value == "":
                            disposition["rejected"] += 1
                            issue(filename, row_number, "MISSING_VALUE", source_id)
                            continue
                        unit = row.get("UNITS", "")
                        conversion = unit_map.get((code, unit))
                        if conversion is not None and conversion[1] == "reject":
                            disposition["rejected"] += 1
                            issue(filename, row_number, "UNSUPPORTED_UNIT_CONVERSION", source_id)
                            continue
                        numeric_value: float | None = None
                        non_finite = False
                        try:
                            numeric_value = float(value)
                            if numeric_value != numeric_value or numeric_value in (float("inf"), float("-inf")):
                                non_finite = True
                        except ValueError:
                            pass
                        if non_finite:
                            disposition["rejected"] += 1
                            issue(filename, row_number, "NON_FINITE_VALUE", source_id)
                            continue
                        if conversion is None and unit:
                            disposition["rejected"] += 1
                            issue(filename, row_number, "UNKNOWN_UNIT", source_id)
                            continue
                        canonical_unit = ""
                        stored_number = None
                        stored_text = None
                        if numeric_value is not None:
                            if conversion is None:
                                disposition["rejected"] += 1
                                issue(filename, row_number, "MISSING_UNIT", source_id)
                                continue
                            canonical_unit, mode, factor, offset = conversion
                            if mode == "text_only":
                                disposition["rejected"] += 1
                                issue(filename, row_number, "MISSING_UNIT", source_id)
                                continue
                            stored_number = numeric_value * factor + offset
                            if stored_number != stored_number or stored_number in (float("inf"), float("-inf")):
                                disposition["rejected"] += 1
                                issue(filename, row_number, "NON_FINITE_VALUE", source_id)
                                continue
                        else:
                            # Text results remain text; their unit is not used for arithmetic.
                            stored_text = value
                            if conversion is not None:
                                canonical_unit = conversion[0]
                        batch.append((
                            patient_id, encounter_id, code, event_date, stored_number,
                            stored_text, canonical_unit, age_at_event,
                            after_death, False, payload_sig,
                        ))
                    disposition["accepted"] += 1

                if len(batch) >= BATCH_SIZE:
                    stage_writer.writerows(batch)
                    batch.clear()

            if batch:
                stage_writer.writerows(batch)
                batch.clear()
        stage_handle.close()
        stage_name = str(stage_path).replace("'", "''")
        if stage_path.stat().st_size:
            connection.execute(f"COPY {table} FROM '{stage_name}' (FORMAT CSV, NULL '')")
        stage_path.unlink(missing_ok=True)
        connection.execute(
            "INSERT INTO row_accounting VALUES (?, ?, ?, ?, ?)",
            [
                filename, input_rows, disposition["accepted"],
                disposition["rejected"], disposition["removed"],
            ],
        )

    if issue_batch:
        _insert_many(connection, "INSERT INTO row_issues VALUES (?, ?, ?, ?)", issue_batch)

    conflict_counts = _set_conflict_flags(connection)
    for filename, rule in all_rule_counts:
        connection.execute(
            "INSERT INTO rule_counts VALUES (?, ?, ?)",
            [filename, rule, all_rule_counts[(filename, rule)]],
        )
    connection.execute("""
        INSERT INTO unmapped_drugs
        SELECT code, COUNT(*) FROM medications
        WHERE unmapped_drug GROUP BY code ORDER BY code
    """)

    text_rows_dropped = apply_output_allowlist(
        connection,
        key,
        shift_dates=shift_dates,
    )
    connection.execute("COMMIT")
    connection.close()

    connection = duckdb.connect(str(db_path), read_only=True)
    _write_csv(
        connection,
        "SELECT file, row_number, rule_code, pseudonymous_id FROM row_issues ORDER BY file, row_number",
        out_dir / "row_issues.csv",
        ["file", "row_number", "rule_code", "pseudonymous_id"],
    )
    _write_csv(
        connection,
        "SELECT code, rows_affected FROM unmapped_drugs ORDER BY code",
        out_dir / "unmapped_drugs.csv",
        ["code", "rows_affected"],
    )
    _write_csv(
        connection,
        "SELECT file, rule_code, rows_affected FROM rule_counts ORDER BY file, rule_code",
        out_dir / "rule_counts.csv",
        ["file", "rule_code", "rows_affected"],
    )
    rows = connection.execute(
        "SELECT file, input_rows, accepted, rejected, removed FROM row_accounting ORDER BY file"
    ).fetchall()
    connection.close()

    by_file = {
        filename: {
            "input": input_count,
            "accepted": accepted,
            "rejected": rejected,
            "removed": removed,
        }
        for filename, input_count, accepted, rejected, removed in rows
    }
    totals = {
        key_name: sum(row[key_name] for row in by_file.values())
        for key_name in ("input", "accepted", "rejected", "removed")
    }
    if totals["input"] != totals["accepted"] + totals["rejected"] + totals["removed"]:
        raise RuntimeError("row-accounting invariant failed")
    summary = {
        "as_of": as_of.isoformat(),
        "files": by_file,
        "totals": totals,
        "same_key_conflict_rows": conflict_counts,
        "date_shifted": shift_dates,
        "text_result_rows_dropped_by_allowlist": text_rows_dropped,
        "outputs": ["clinvault.duckdb", "row_issues.csv", "rule_counts.csv", "unmapped_drugs.csv"],
    }
    (out_dir / "run_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return summary
