from __future__ import annotations

import csv
import datetime as dt
import shutil
import tempfile
import secrets
from pathlib import Path
from typing import Any

import duckdb

from .pipeline import FILES, run_pipeline


class CanaryError(RuntimeError):
    """Safe-to-display canary failure with no planted values."""


def _plant_canaries(patients_csv: Path) -> list[str]:
    try:
        with patients_csv.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            headers = reader.fieldnames or []
        required = {
            "Id", "BIRTHDATE", "DEATHDATE", "SSN", "DRIVERS",
            "PASSPORT", "FIRST", "LAST", "ADDRESS",
        }
        if not required.issubset(headers):
            raise CanaryError("patient file lacks canary fields")

        nonce = secrets.token_hex(8).upper()
        ssn_digits = f"{secrets.randbelow(1_000_000_000):09d}"
        planted = {
            "Id": f"CANARY_PATIENT_ID_{nonce}",
            "BIRTHDATE": "1984-05-06",
            "DEATHDATE": "",
            "SSN": f"{ssn_digits[:3]}-{ssn_digits[3:5]}-{ssn_digits[5:]}",
            "DRIVERS": f"CANARY_LICENSE_{nonce}",
            "PASSPORT": f"CANARY_PASSPORT_{nonce}",
            "FIRST": f"CANARY_FIRST_{nonce}",
            "LAST": f"CANARY_LAST_{nonce}",
            "ADDRESS": f"CANARY_ADDRESS_{nonce} MAIN STREET",
        }
        if "CITY" in headers:
            planted["CITY"] = f"CANARY_CITY_{nonce}"
        if "ZIP" in headers:
            planted["ZIP"] = f"CANARY_ZIP_{nonce}"

        with patients_csv.open("a", encoding="utf-8", newline="") as target:
            csv.DictWriter(target, fieldnames=headers).writerow(
                {column: planted.get(column, "") for column in headers}
            )
        return [
            value for column, value in planted.items()
            if column not in {"BIRTHDATE", "DEATHDATE"} and value
        ]
    except CanaryError:
        raise
    except Exception:
        raise CanaryError("could not plant synthetic canaries") from None


def _database_has_canary(database: Path, tokens: list[str]) -> tuple[bool, int]:
    connection: duckdb.DuckDBPyConnection | None = None
    checked_columns = 0
    try:
        if any(not token for token in tokens):
            raise CanaryError("empty synthetic canary")
        connection = duckdb.connect(str(database), read_only=True)
        text_columns = connection.execute("""
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'main'
              AND data_type IN ('VARCHAR', 'JSON')
        """).fetchall()
        for table, column in text_columns:
            checked_columns += 1
            safe_table = '"' + table.replace('"', '""') + '"'
            safe_column = '"' + column.replace('"', '""') + '"'
            checks = " OR ".join(
                f"contains(lower(CAST({safe_column} AS VARCHAR)), ?)"
                for _ in tokens
            )
            hit = connection.execute(
                f"SELECT COUNT(*) FROM {safe_table} WHERE {checks}",
                [token.casefold() for token in tokens],
            ).fetchone()[0]
            if hit:
                return True, checked_columns
        return False, checked_columns
    except Exception:
        raise CanaryError("could not scan the generated database") from None
    finally:
        if connection is not None:
            connection.close()


def _scan_outputs(out_dir: Path, tokens: list[str]) -> dict[str, int]:
    files = [path for path in out_dir.rglob("*") if path.is_file()]
    for path in files:
        try:
            max_token_length = max(len(token.encode("utf-8")) for token in tokens)
            overlap = max_token_length - 1
            tail = b""
            with path.open("rb") as handle:
                while chunk := handle.read(1024 * 1024):
                    content = tail + chunk.lower()
                    if any(token.casefold().encode("utf-8") in content for token in tokens):
                        raise CanaryError("privacy canary found in generated output")
                    tail = content[-overlap:] if overlap else b""
        except OSError:
            raise CanaryError("could not scan a generated output") from None

    database = out_dir / "clinvault.duckdb"
    if not database.is_file():
        raise CanaryError("pipeline did not create its database")
    found, columns_scanned = _database_has_canary(database, tokens)
    if found:
        raise CanaryError("privacy canary found in database contents")
    return {"files_scanned": len(files), "database_text_columns_scanned": columns_scanned}


def run_privacy_canary(data_dir: Path, as_of: dt.date) -> dict[str, Any]:
    """Copy the four inputs, plant fake PHI, run the pipeline, and scan outputs."""
    data_dir = Path(data_dir)
    if not data_dir.is_dir() or any(not (data_dir / name).is_file() for name in FILES):
        raise CanaryError("data folder must contain all four CSV files")

    try:
        with tempfile.TemporaryDirectory(prefix="clinvault-canary-") as temp:
            root = Path(temp)
            copied_data = root / "data"
            copied_data.mkdir()
            for filename in FILES:
                shutil.copyfile(data_dir / filename, copied_data / filename)
            tokens = _plant_canaries(copied_data / "patients.csv")
            output = root / "output"
            try:
                run_pipeline(copied_data, output, as_of)
            except Exception:
                raise CanaryError("canary pipeline failed") from None
            scanned = _scan_outputs(output, tokens)
            return {
                "passed": True,
                "canaries_scanned": len(tokens),
                **scanned,
            }
    except CanaryError:
        raise
    except Exception:
        raise CanaryError("privacy canary could not complete") from None
