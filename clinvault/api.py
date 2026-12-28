from __future__ import annotations

import html
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qs

import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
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


def _research_page(
    values: dict[str, str] | None = None,
    message: str = "",
    count: int | None = None,
) -> str:
    values = values or {}

    def field(name: str, default: str) -> str:
        return html.escape(values.get(name, default), quote=True)

    if count is not None:
        result_html = (
            "<div id='result' class='result' role='status' aria-live='polite'>"
            f"<span>Patients matching the filters</span><strong class='answer'>{count}</strong>"
            "</div>"
        )
    elif message:
        result_html = (
            "<p id='result' class='result-message' role='status' aria-live='polite'>"
            f"{html.escape(message)}</p>"
        )
    else:
        result_html = "<p id='result' role='status' aria-live='polite'></p>"

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ClinVault — private cohort counts</title>
  <style>
    :root {{ color-scheme: light; font: 16px/1.5 system-ui, sans-serif; color: #172033; background: #f3f6fb; }}
    body {{ margin: 0; }}
    header {{ background: #173b70; color: white; padding: 1.25rem max(1.25rem, calc((100% - 60rem) / 2)); }}
    header h1 {{ margin: 0; font-size: 1.5rem; }}
    header p {{ margin: .15rem 0 0; color: #e2eaf8; }}
    main {{ max-width: 60rem; margin: 2.5rem auto; padding: 0 1rem; }}
    .question {{ margin-bottom: 1.25rem; }}
    .question h2 {{ margin-bottom: .25rem; }}
    .card {{ background: white; border: 1px solid #d8e0ec; border-radius: 1rem; box-shadow: 0 8px 28px #173b7012; padding: 1.5rem; }}
    .form-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1rem 1.25rem; }}
    label {{ display: block; font-weight: 650; }}
    label small {{ display: block; color: #52627a; font-weight: 400; }}
    input {{ box-sizing: border-box; margin-top: .35rem; padding: .65rem .7rem; width: 100%; border: 1px solid #aebbd0; border-radius: .45rem; font: inherit; }}
    .actions {{ display: flex; flex-wrap: wrap; gap: .75rem; margin-top: 1.25rem; }}
    button {{ border: 0; border-radius: .5rem; padding: .7rem 1rem; font: inherit; font-weight: 650; cursor: pointer; }}
    .primary {{ color: white; background: #174e91; }}
    .secondary {{ color: #173b70; background: #e7edf6; }}
    .result {{ margin-top: 1.5rem; }}
    .answer {{ display: block; font-size: clamp(3rem, 9vw, 5rem); line-height: 1.1; color: #174e91; }}
    .result-message {{ font-weight: 700; }}
    .loading {{ color: #52627a; }}
    @media (max-width: 600px) {{
      main {{ margin-top: 1.25rem; }}
      .card {{ padding: 1rem; }}
      .form-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <header>
    <h1>ClinVault</h1>
    <p>Privacy-first clinical cohort counts. No individual records are shown.</p>
  </header>
  <main>
    <section class="question">
      <h2>Research question</h2>
      <p>How many adults with type 2 diabetes had an HbA1c above 5.7% after their first metformin use?</p>
    </section>
    <section class="card" aria-labelledby="filters-title">
      <h2 id="filters-title">Cohort filters</h2>
      <form id="cohort-form" method="post" action="/research">
        <div class="form-grid">
          <label>Diagnosis
            <small>Diabetes (SNOMED 44054006)</small>
            <input name="diagnosis_code" value="{field('diagnosis_code', '44054006')}" required>
          </label>
          <label>Drug ingredient
            <small>Generic ingredient name</small>
            <input name="drug_ingredient" value="{field('drug_ingredient', 'metformin')}" required>
          </label>
          <label>Lab
            <small>HbA1c (LOINC 4548-4)</small>
            <input name="lab_code" value="{field('lab_code', '4548-4')}" required>
          </label>
          <label>HbA1c threshold
            <small>Canonical unit: %; comparison is strictly greater than</small>
            <input type="number" name="lab_value_gt" step="any"
                   value="{field('lab_value_gt', '5.7')}" required>
          </label>
          <label>Minimum age at first drug use
            <small>Completed years</small>
            <input type="number" name="min_age_at_first_drug" min="0" max="120"
                   value="{field('min_age_at_first_drug', '18')}" required>
          </label>
        </div>
        <input type="hidden" name="lab_unit" value="%">
        <input type="hidden" name="after_first_drug" value="true">
        <div class="actions">
          <button class="primary" type="submit">Count patients</button>
          <button class="secondary" id="reset-research" type="button">Reset to research question</button>
        </div>
      </form>
      {result_html}
    </section>
  </main>
  <script>
    document.getElementById("cohort-form").addEventListener("submit", () => {{
      const result = document.getElementById("result");
      result.textContent = "Counting patients…";
      result.classList.add("loading");
      document.querySelector(".primary").disabled = true;
    }});
    document.getElementById("reset-research").addEventListener("click", () => {{
      const form = document.getElementById("cohort-form");
      form.elements.diagnosis_code.value = "44054006";
      form.elements.drug_ingredient.value = "metformin";
      form.elements.lab_code.value = "4548-4";
      form.elements.lab_value_gt.value = "5.7";
      form.elements.min_age_at_first_drug.value = "18";
      form.elements.lab_unit.value = "%";
      form.elements.after_first_drug.value = "true";
      const result = document.getElementById("result");
      result.textContent = "";
      result.classList.remove("loading");
      document.querySelector(".primary").disabled = false;
    }});
  </script>
</body>
</html>"""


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
        raise HTTPException(status_code=503, detail="Service unavailable.")

    connection: duckdb.DuckDBPyConnection | None = None
    try:
        connection = duckdb.connect(str(database), read_only=True)
        total_patients = connection.execute(
            "SELECT COUNT(DISTINCT patient_id) FROM patients"
        ).fetchone()[0]
        sql, params = build_count_query(query)
        count = connection.execute(sql, params).fetchone()[0]
    except duckdb.Error:
        raise HTTPException(status_code=503, detail="Service unavailable.") from None
    finally:
        if connection is not None:
            connection.close()

    if count < MIN_CELL_SIZE or total_patients - count < MIN_CELL_SIZE:
        raise HTTPException(status_code=403, detail="Count suppressed for privacy.")
    return int(count)


def create_app(database: Path) -> FastAPI:
    app = FastAPI(title="ClinVault Aggregate API", version="0.1.0")
    database_path = Path(database).expanduser().resolve()

    @app.exception_handler(RequestValidationError)
    async def safe_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        # Never echo submitted values in validation errors.
        return JSONResponse(
            status_code=422,
            content={"detail": "Invalid input."},
        )

    @app.post("/aggregate-count", response_model=AggregateCount)
    def aggregate_count(query: AggregateFilter) -> AggregateCount:
        return AggregateCount(count=count_patients(database_path, query))

    @app.get("/", response_class=HTMLResponse)
    def research_form() -> HTMLResponse:
        return HTMLResponse(_research_page())

    @app.post("/research", response_class=HTMLResponse)
    async def research_form_result(request: Request) -> HTMLResponse:
        try:
            raw_fields = parse_qs(
                (await request.body()).decode("utf-8"),
                keep_blank_values=True,
                strict_parsing=True,
            )
            if any(len(values) != 1 for values in raw_fields.values()):
                raise ValueError("repeated form fields")
            submitted = {name: values[0] for name, values in raw_fields.items()}
            clean_values = {
                name: value for name, value in submitted.items() if value != ""
            }
            query = AggregateFilter.model_validate(clean_values)
        except Exception:
            return HTMLResponse(
                _research_page(message="Invalid input. Please review the filters."),
                status_code=422,
            )

        try:
            count = count_patients(database_path, query)
        except HTTPException as exc:
            if exc.status_code == 403:
                message = "Refused: small group or complement is below 10."
            elif exc.status_code == 422:
                message = "Invalid input."
            else:
                message = "Service unavailable."
            return HTMLResponse(
                _research_page(submitted, message),
                status_code=exc.status_code,
            )
        return HTMLResponse(_research_page(submitted, count=count))

    return app
