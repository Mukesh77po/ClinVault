from __future__ import annotations

import datetime as dt
import json
import tempfile
from pathlib import Path
from typing import Any

import duckdb

from .api import MIN_CELL_SIZE
from .independent import count_research_question
from .pipeline import FILES, run_pipeline


class VerificationError(RuntimeError):
    """A safe verification failure with no patient-level details."""


ENGINE_QUERY = """
    WITH ranked_metformin AS (
        SELECT m.patient_id, m.start_date, m.age_at_start,
               ROW_NUMBER() OVER (
                   PARTITION BY m.patient_id
                   ORDER BY m.start_date, m.code
               ) AS row_number
        FROM medications AS m
        JOIN drug_ingredient AS di ON di.code = m.code
        WHERE di.ingredient = 'metformin'
    ),
    first_metformin AS (
        SELECT patient_id, start_date AS first_date, age_at_start
        FROM ranked_metformin
        WHERE row_number = 1
    )
    SELECT COUNT(DISTINCT p.patient_id)
    FROM patients AS p
    JOIN first_metformin AS fm ON fm.patient_id = p.patient_id
    WHERE fm.age_at_start >= 18
      AND EXISTS (
          SELECT 1 FROM conditions AS c
          WHERE c.patient_id = p.patient_id AND c.code = '44054006'
      )
      AND EXISTS (
          SELECT 1 FROM observations AS o
          WHERE o.patient_id = p.patient_id
            AND o.code = '4548-4'
            AND o.canonical_unit = '%'
            AND o.value_number > 5.7
            AND o.event_date > fm.first_date
      )
"""


def _engine_result(database: Path) -> tuple[int, int]:
    connection: duckdb.DuckDBPyConnection | None = None
    try:
        connection = duckdb.connect(str(database), read_only=True)
        count = connection.execute(ENGINE_QUERY).fetchone()[0]
        total = connection.execute(
            "SELECT COUNT(DISTINCT patient_id) FROM patients"
        ).fetchone()[0]
        return int(count), int(total)
    except duckdb.Error:
        raise VerificationError("engine verification query failed") from None
    finally:
        if connection is not None:
            connection.close()


def verify_research_result(
    data_dir: Path,
    out_dir: Path,
    as_of: dt.date,
) -> dict[str, Any]:
    """Compare independent CSV/Python and DuckDB answers with shifting on/off."""
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    if not data_dir.is_dir() or any(not (data_dir / name).is_file() for name in FILES):
        raise VerificationError("data folder must contain all four CSV files")

    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "verification.json"
    if report_path.exists():
        raise VerificationError("verification report already exists")

    try:
        python_count, python_total = count_research_question(data_dir, as_of)
        with tempfile.TemporaryDirectory(prefix="clinvault-verify-") as temp:
            root = Path(temp)
            shifted_dir = root / "shifted"
            unshifted_dir = root / "unshifted"
            run_pipeline(data_dir, shifted_dir, as_of, shift_dates=True)
            run_pipeline(data_dir, unshifted_dir, as_of, shift_dates=False)
            shifted_count, shifted_total = _engine_result(
                shifted_dir / "clinvault.duckdb"
            )
            unshifted_count, unshifted_total = _engine_result(
                unshifted_dir / "clinvault.duckdb"
            )
    except VerificationError:
        raise
    except Exception:
        raise VerificationError("independent verification could not complete") from None

    matches_shifted = python_count == shifted_count and python_total == shifted_total
    matches_unshifted = (
        python_count == unshifted_count and python_total == unshifted_total
    )
    if not matches_shifted or not matches_unshifted:
        raise VerificationError(
            "independent Python result does not match both engine runs"
        )

    suppressed = (
        python_count < MIN_CELL_SIZE
        or python_total - python_count < MIN_CELL_SIZE
    )
    report = {
        "as_of": as_of.isoformat(),
        "independent_python_matches_shifted_engine": matches_shifted,
        "independent_python_matches_unshifted_engine": matches_unshifted,
        "answer_suppressed": suppressed,
        "research_answer": None if suppressed else python_count,
    }
    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report
