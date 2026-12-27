from __future__ import annotations

from pathlib import Path
from typing import Annotated

import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator


MIN_CELL_SIZE = 10
FilterText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
FilterCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
Age = Annotated[int, Field(ge=0, le=120)]


class AggregateFilter(BaseModel):
    """The only filters accepted by the aggregate-count endpoint."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    diagnosis_code: FilterCode | None = None
    drug_code: FilterCode | None = None
    drug_ingredient: FilterText | None = None
    lab_code: FilterCode | None = None
    lab_unit: FilterText | None = None
    lab_value_gt: FiniteFloat | None = None
    after_first_drug: bool = False
    min_age_at_first_drug: Age | None = None
    max_age_at_first_drug: Age | None = None
    min_event_age: Age | None = None
    max_event_age: Age | None = None

    @model_validator(mode="after")
    def validate_filter_combination(self) -> "AggregateFilter":
        has_drug = self.drug_code is not None or self.drug_ingredient is not None
        if self.drug_code is not None and self.drug_ingredient is not None:
            raise ValueError("choose one drug selector")
        if not any((self.diagnosis_code, has_drug, self.lab_code)):
            raise ValueError("at least one cohort filter is required")
        if self.lab_code is None and any((
            self.lab_unit,
            self.lab_value_gt is not None,
            self.min_event_age is not None,
            self.max_event_age is not None,
        )):
            raise ValueError("lab filters require a lab code")
        if self.after_first_drug and (not has_drug or self.lab_code is None):
            raise ValueError("after_first_drug requires a drug and lab filter")
        if (
            self.min_age_at_first_drug is not None
            or self.max_age_at_first_drug is not None
        ) and not has_drug:
            raise ValueError("first-drug age filters require a drug")
        if self.min_age_at_first_drug is not None and self.max_age_at_first_drug is not None:
            if self.min_age_at_first_drug > self.max_age_at_first_drug:
                raise ValueError("age range is invalid")
        if self.min_event_age is not None and self.max_event_age is not None:
            if self.min_event_age > self.max_event_age:
                raise ValueError("age range is invalid")
        return self


class AggregateCount(BaseModel):
    count: int


def build_count_query(query: AggregateFilter) -> tuple[str, list[object]]:
    """Build SQL only from fixed fragments; all user values are parameters."""
    ctes: list[str] = []
    joins: list[str] = []
    predicates: list[str] = []
    params: list[object] = []

    has_drug = query.drug_code is not None or query.drug_ingredient is not None
    if has_drug:
        if query.drug_code is not None:
            drug_source = "FROM medications AS m"
            drug_filter = "m.code = ?"
            drug_value = query.drug_code
        else:
            drug_source = (
                "FROM medications AS m "
                "JOIN drug_ingredient AS di ON di.code = m.code"
            )
            drug_filter = "di.ingredient = ?"
            drug_value = query.drug_ingredient.casefold()

        ctes.append(f"""
            first_drug AS (
                SELECT patient_id, start_date AS first_date,
                       age_at_start AS age_at_first
                FROM (
                    SELECT m.patient_id, m.start_date, m.age_at_start,
                           ROW_NUMBER() OVER (
                               PARTITION BY m.patient_id
                               ORDER BY m.start_date, m.code
                           ) AS row_number
                    {drug_source}
                    WHERE {drug_filter}
                ) AS ranked_drugs
                WHERE row_number = 1
            )
        """)
        joins.append("JOIN first_drug AS fd ON fd.patient_id = p.patient_id")
        params.append(drug_value)

    if query.diagnosis_code is not None:
        predicates.append("""
            EXISTS (
                SELECT 1 FROM conditions AS c
                WHERE c.patient_id = p.patient_id AND c.code = ?
            )
        """)
        params.append(query.diagnosis_code)

    if query.min_age_at_first_drug is not None:
        predicates.append("fd.age_at_first >= ?")
        params.append(query.min_age_at_first_drug)
    if query.max_age_at_first_drug is not None:
        predicates.append("fd.age_at_first <= ?")
        params.append(query.max_age_at_first_drug)

    if query.lab_code is not None:
        lab_predicates = ["o.patient_id = p.patient_id", "o.code = ?"]
        lab_params: list[object] = [query.lab_code]
        if query.lab_value_gt is not None:
            lab_predicates.append("o.value_number > ?")
            lab_params.append(float(query.lab_value_gt))
        if query.lab_unit is not None:
            lab_predicates.append("o.canonical_unit = ?")
            lab_params.append(query.lab_unit)
        if query.after_first_drug:
            lab_predicates.append("o.event_date > fd.first_date")
        if query.min_event_age is not None:
            lab_predicates.append("o.age_at_event >= ?")
            lab_params.append(query.min_event_age)
        if query.max_event_age is not None:
            lab_predicates.append("o.age_at_event <= ?")
            lab_params.append(query.max_event_age)
        predicates.append(
            "EXISTS (SELECT 1 FROM observations AS o WHERE "
            + " AND ".join(lab_predicates)
            + ")"
        )
        params.extend(lab_params)

    with_clause = "WITH " + ", ".join(ctes) if ctes else ""
    join_clause = " ".join(joins)
    where_clause = " AND ".join(predicates) if predicates else "TRUE"
    sql = f"""
        {with_clause}
        SELECT COUNT(DISTINCT p.patient_id)
        FROM patients AS p
        {join_clause}
        WHERE {where_clause}
    """
    return sql, params


def count_patients(database: Path, query: AggregateFilter) -> int:
    database = Path(database)
    if not database.is_file():
        raise HTTPException(status_code=503, detail="Aggregate query unavailable.")

    connection: duckdb.DuckDBPyConnection | None = None
    try:
        connection = duckdb.connect(str(database), read_only=True)
        total_patients = connection.execute(
            "SELECT COUNT(DISTINCT patient_id) FROM patients"
        ).fetchone()[0]
        sql, params = build_count_query(query)
        count = connection.execute(sql, params).fetchone()[0]
    except duckdb.Error:
        raise HTTPException(status_code=500, detail="Aggregate query unavailable.") from None
    finally:
        if connection is not None:
            connection.close()

    if count < MIN_CELL_SIZE or total_patients - count < MIN_CELL_SIZE:
        raise HTTPException(status_code=403, detail="Count suppressed for privacy.")
    return int(count)


def create_app(database: Path) -> FastAPI:
    app = FastAPI(title="ClinVault Aggregate API", version="0.1.0")
    database_path = Path(database)

    @app.exception_handler(RequestValidationError)
    async def safe_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        # Never echo submitted values in validation errors.
        return JSONResponse(
            status_code=422,
            content={"detail": "Invalid typed filter request."},
        )

    @app.post("/aggregate-count", response_model=AggregateCount)
    def aggregate_count(query: AggregateFilter) -> AggregateCount:
        return AggregateCount(count=count_patients(database_path, query))

    return app
