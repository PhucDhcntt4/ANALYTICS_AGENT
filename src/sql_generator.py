"""Compile a validated AnalysisPlan into guarded BigQuery SQL."""

from __future__ import annotations

import json
import logging
import re
from types import SimpleNamespace
from typing import Any, Iterable

import sqlglot
from pydantic import ValidationError
from sqlglot import exp

from .ai_provider import close_ai_client, create_ai_client, generate_structured
from .analysis_plan import AnalysisPlan, FilterCondition
from .analysis_validator import resolve_dimension_spec, validate_analysis_plan
from .bigquery_runtime import bigquery_dataset_id, check_bigquery_sql
from .config import load_settings
from .prompt_loader import render_prompt
from .semantic import catalog
from .sql_plan import SQLPlan, validate_sql_plan_contract
from .sql_audit import write_sql_audit
from .structured_sql_compiler import compile_plan
from .semantic_resolver import default_business_filters


class SQLGenerationError(ValueError):
    """Generated SQL does not implement the validated AnalysisPlan."""


logger = logging.getLogger(__name__)


def _field_table(reference: str) -> str:
    return reference.split(".", 1)[0]


def _required_tables(plan: AnalysisPlan, metadata: dict[str, Any]) -> set[str]:
    entities = metadata["entities"]
    concepts = metadata.get("business_concepts", {})
    result = {entities[plan.entity]["base_table"]}
    for metric in plan.metrics:
        specification = metadata["metrics"][metric.name]
        result.add(specification["source"])
        result.update(
            specification.get("compiler", {}).get("required_tables", [])
        )
    result.update(_field_table(item.field) for item in plan.dimensions)
    result.update(_field_table(item.field) for item in plan.filters)
    result.update(_field_table(item.field) for item in plan.calculations)
    for calculation in plan.calculations:
        result.update(_field_table(item.field) for item in calculation.filters)
    for scope in plan.scopes:
        result.add(scope.source)
        result.update(_field_table(f.field) for f in scope.filters)
    for event in plan.event_conditions:
        result.add(event.source)
        result.update(_field_table(item.field) for item in event.filters)
    if plan.time_range:
        result.add(_field_table(plan.time_range.field))
    for name in plan.concepts:
        concept = concepts[name]
        if concept.get("source_entity"):
            result.add(entities[concept["source_entity"]]["base_table"])
        for key in ("customer_key", "event_key", "event_time", "field"):
            if key in concept:
                result.add(_field_table(concept[key]))
        for condition in concept.get("required_filters", []):
            result.add(_field_table(condition["field"]))
    return result


def build_sql_metadata(
    plan: AnalysisPlan,
    semantic_catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return only metadata required to compile this validated plan."""

    data = semantic_catalog or catalog()
    validate_analysis_plan(plan, data)
    required_tables = _required_tables(plan, data)
    selected_dimensions = {}
    for request in plan.dimensions:
        name, spec = resolve_dimension_spec(data, request.field)
        selected_dimensions[request.field] = {"name": name, **spec}
    resolved_default_filters = {
        source: [
            condition.model_dump(mode="json")
            for condition in default_business_filters(plan, source, data)
        ]
        for source in required_tables
    }
    resolved_default_filters = {
        source: conditions
        for source, conditions in resolved_default_filters.items()
        if conditions
    }
    return {
        "dataset": bigquery_dataset_id(),
        "timezone": data["business"]["timezone"],
        "currency": data["business"]["currency"],
        "entity": data["entities"][plan.entity],
        "metrics": {
            request.name: data["metrics"][request.name]
            for request in plan.metrics
        },
        "dimensions": selected_dimensions,
        "business_notes": data["business"].get("notes", []),
        "concepts": {
            name: data["business_concepts"][name]
            for name in plan.concepts
        },
        "filter_rules": {
            reference: spec
            for reference, spec in data.get("filter_rules", {}).items()
            if _field_table(reference) in required_tables
        },
        "default_filters": resolved_default_filters,
        "tables": {name: data["tables"][name] for name in required_tables},
        "relationships": [
            relation
            for relation in data.get("relationships", [])
            if _field_table(relation["from"]) in required_tables
            and _field_table(relation["to"]) in required_tables
        ],
    }


def _output_aliases(sql: str) -> set[str]:
    try:
        tree = sqlglot.parse_one(sql, read="bigquery")
    except sqlglot.errors.ParseError as exc:
        raise SQLGenerationError("Cannot parse generated SQL") from exc
    return {
        expression.alias_or_name.casefold()
        for expression in tree.selects
        if expression.alias_or_name
    }


def _selected_expressions(sql: str, alias: str) -> list[exp.Expression]:
    """Return every SELECT expression defining ``alias`` across the query.

    Deterministic reports frequently aggregate a source field in one CTE and
    then pass the resulting alias through calendar-fill, window-comparison and
    final projection CTEs.  Looking only at the final SELECT incorrectly treats
    that safe alias reference as if it were supposed to read the raw fact
    column again.  Keeping every definition lets validation follow that simple
    lineage while still requiring at least one genuine source aggregation.
    """

    try:
        tree = sqlglot.parse_one(sql, read="bigquery")
    except sqlglot.errors.ParseError:
        return []
    result: list[exp.Expression] = []
    for select in tree.find_all(exp.Select):
        for expression in select.expressions:
            if expression.alias_or_name.casefold() == alias.casefold():
                result.append(
                    expression.this
                    if isinstance(expression, exp.Alias)
                    else expression
                )
    return result


def _validate_calculation_expression(
    sql: str,
    calculation: Any,
) -> None:
    expressions = _selected_expressions(sql, calculation.alias)
    if not expressions:
        return
    expected_column = calculation.field.rsplit(".", 1)[-1].casefold()
    aggregate_type = {
        "sum": exp.Sum,
        "count": exp.Count,
        "count_distinct": exp.Count,
        "min": exp.Min,
        "max": exp.Max,
        "avg": exp.Avg,
    }[calculation.operation]
    all_columns: set[str] = set()
    found_source_column = False
    found_operation = False
    for expression in expressions:
        columns = {
            column.name.casefold()
            for column in expression.find_all(exp.Column)
        }
        all_columns.update(columns)
        if expected_column not in columns:
            continue
        found_source_column = True
        aggregate = expression.find(aggregate_type)
        if aggregate is None:
            continue
        if (
            calculation.operation == "count_distinct"
            and aggregate.find(exp.Distinct) is None
        ):
            continue
        found_operation = True
        break

    if not found_source_column:
        raise SQLGenerationError(
            f"Calculation {calculation.alias!r} must use column "
            f"{calculation.field}, got columns {sorted(all_columns)}"
        )
    if not found_operation:
        suffix = (
            " COUNT DISTINCT"
            if calculation.operation == "count_distinct"
            else f" {calculation.operation}"
        )
        raise SQLGenerationError(
            f"Calculation {calculation.alias!r} must use{suffix}"
        )


def _expected_aliases(
    plan: AnalysisPlan,
    metadata: dict[str, Any],
) -> set[str]:
    result: set[str] = set()
    for metric in plan.metrics:
        output_fields = (
            metadata["metrics"][metric.name]
            .get("compiler", {})
            .get("output_fields")
        )
        if output_fields:
            result.update(output_fields)
        else:
            result.add(metric.alias or metric.name)
    result.update(
        dimension.alias or dimension.field.rsplit(".", 1)[-1]
        for dimension in plan.dimensions
    )
    result.update(calculation.alias for calculation in plan.calculations)
    if plan.comparison:
        metric = next(m for m in plan.metrics if m.name == plan.comparison.metric)
        alias = metric.alias or metric.name
        result.add(alias + "_previous")
        if plan.comparison.include_absolute_change: result.add(alias + "_change")
        if plan.comparison.include_percentage_change: result.add(alias + "_change_pct")
    return {name.casefold() for name in result}


def _parameter_values(plan: SQLPlan) -> list[str]:
    return [str(parameter.value).casefold() for parameter in plan.parameters]


def _filter_is_represented(
    sql: str,
    sql_plan: SQLPlan,
    condition: FilterCondition,
) -> bool:
    lowered_sql = sql.casefold()
    column_name = condition.field.rsplit(".", 1)[-1].casefold()
    if not re.search(rf"\b{re.escape(column_name)}\b", lowered_sql):
        return False
    if condition.operator == "is_null":
        return "is null" in lowered_sql
    if condition.operator == "is_not_null":
        return "is not null" in lowered_sql

    values: Iterable[Any]
    if condition.operator in {"in", "not_in", "between"}:
        values = condition.value
    else:
        values = (condition.value,)
    available = _parameter_values(sql_plan)
    return all(
        str(value).casefold() in available
        or f"'{str(value).casefold()}'" in lowered_sql
        or (
            str(value).casefold() in {"true", "false"}
            and str(value).casefold() in lowered_sql
        )
        for value in values
    )


def validate_generated_sql(
    analysis_plan: AnalysisPlan,
    sql_plan: SQLPlan,
    semantic_catalog: dict[str, Any] | None = None,
) -> None:
    """Validate that SQL implements exactly the approved semantic plan."""

    data = semantic_catalog or catalog()
    validate_analysis_plan(analysis_plan, data)
    validate_sql_plan_contract(sql_plan)
    if sql_plan.status != "sql":
        raise SQLGenerationError("A valid AnalysisPlan must generate status=sql")

    try:
        checked_sql, referenced_tables, _ = check_bigquery_sql(sql_plan.sql)
    except Exception as exc:
        raise SQLGenerationError(f"SQL Guard rejected the query: {exc}") from exc

    required_tables = _required_tables(analysis_plan, data)
    referenced = set(referenced_tables)
    unexpected = sorted(referenced - required_tables)
    missing_tables = sorted(required_tables - referenced)
    if unexpected:
        raise SQLGenerationError(f"SQL added tables outside the plan: {unexpected}")
    if missing_tables:
        raise SQLGenerationError(f"SQL is missing required tables: {missing_tables}")

    expected_aliases = _expected_aliases(analysis_plan, data)
    actual_aliases = _output_aliases(checked_sql)
    if actual_aliases - expected_aliases:
        raise SQLGenerationError(f"Unexpected output aliases: {sorted(actual_aliases - expected_aliases)}")
    missing_aliases = sorted(expected_aliases - actual_aliases)
    if missing_aliases:
        raise SQLGenerationError(
            f"Final SELECT is missing output aliases: {missing_aliases}"
        )

    for calculation in analysis_plan.calculations:
        _validate_calculation_expression(checked_sql, calculation)
    for metric in analysis_plan.metrics:
        definition = data["metrics"][metric.name].get("compiler", {})
        if definition.get("operation") and definition.get("field"):
            _validate_calculation_expression(
                checked_sql,
                SimpleNamespace(
                    alias=metric.alias or metric.name,
                    operation=definition["operation"],
                    field=definition["field"],
                ),
            )

    deterministic = compile_plan(analysis_plan, data, bigquery_dataset_id())
    if deterministic is not None:
        if deterministic.sql != sql_plan.sql or deterministic.parameters != sql_plan.parameters:
            raise SQLGenerationError("SQL differs from deterministic compilation of the approved plan")
        return
    for source in ("order_items", "customers"):
        if source not in required_tables:
            continue
        for condition in default_business_filters(analysis_plan, source, data):
            if not _filter_is_represented(checked_sql, sql_plan, condition):
                raise SQLGenerationError(
                    f"SQL is missing a default business filter: {condition.field}"
                )
    parameter_map = {parameter.name: parameter for parameter in sql_plan.parameters}
    if analysis_plan.time_range:
        for name, value in (
            ("start_date", analysis_plan.time_range.start),
            ("end_date", analysis_plan.time_range.end),
        ):
            parameter = parameter_map.get(name)
            if parameter is None:
                raise SQLGenerationError(f"Time range is missing parameter @{name}")
            if parameter.value != value:
                raise SQLGenerationError(
                    f"Parameter @{name} does not match AnalysisPlan"
                )

    for condition in analysis_plan.filters:
        if not _filter_is_represented(checked_sql, sql_plan, condition):
            raise SQLGenerationError(
                f"SQL is missing an AnalysisPlan filter: {condition.field}"
            )

    nested_conditions = []
    for scope in analysis_plan.scopes:
        nested_conditions.extend(scope.filters)
    for event in analysis_plan.event_conditions:
        nested_conditions.extend(event.filters)
    for calculation in analysis_plan.calculations:
        nested_conditions.extend(calculation.filters)
    for condition in nested_conditions:
        if not _filter_is_represented(checked_sql, sql_plan, condition):
            raise SQLGenerationError(
                "SQL is missing a scoped AnalysisPlan filter: "
                f"{condition.field}"
            )

    for concept_name in analysis_plan.concepts:
        concept = data["business_concepts"][concept_name]
        for raw_filter in concept.get("required_filters", []):
            condition = FilterCondition.model_validate(raw_filter)
            if not _filter_is_represented(checked_sql, sql_plan, condition):
                raise SQLGenerationError(
                    "SQL is missing a required filter for concept "
                    f"{concept_name!r}: {condition.field}"
                )


def generate_sql(
    analysis_plan: AnalysisPlan,
    *,
    ai_client: Any | None = None,
    semantic_catalog: dict[str, Any] | None = None,
    execution_feedback: str | None = None,
    max_attempts: int = 3,
    audit_context: dict[str, str] | None = None,
) -> SQLPlan:
    """Generate guarded SQL from a validated AnalysisPlan only."""

    if not 1 <= max_attempts <= 5:
        raise ValueError("max_attempts must be between 1 and 5")
    data = semantic_catalog or catalog()
    validate_analysis_plan(analysis_plan, data)
    if analysis_plan.status == "clarify":
        return SQLPlan(
            status="clarify",
            sql="",
            parameters=[],
            clarification=analysis_plan.clarification,
            explanation=analysis_plan.explanation,
        )

    deterministic = compile_plan(
        analysis_plan,
        data,
        bigquery_dataset_id(),
    )
    if deterministic is not None:
        if execution_feedback:
            raise SQLGenerationError("Deterministic compiler failed at execution; inspect compiler/metadata instead of retrying identical SQL")
        validate_generated_sql(analysis_plan, deterministic, data)
        return deterministic

    if not load_settings().allow_llm_sql_fallback:
        return SQLPlan(status="clarify", sql="", parameters=[], clarification="Phép phân tích này chưa được compiler hỗ trợ đầy đủ. Hệ thống không chạy SQL chưa kiểm chứng nghiệp vụ.", explanation="Unsupported deterministic capability")
    metadata = build_sql_metadata(analysis_plan, data)
    generator_input = {
        "analysis_plan": analysis_plan.model_dump(mode="json"),
        "metadata": metadata,
    }
    if execution_feedback:
        generator_input["execution_feedback"] = execution_feedback[:8000]
    instructions = render_prompt(
        "sql_generator.txt",
        dataset=bigquery_dataset_id(),
    )
    contents = json.dumps(generator_input, ensure_ascii=False, indent=2)
    handle = create_ai_client(load_settings(), injected_client=ai_client)

    try:
        for attempt in range(max_attempts):
            sql_plan = None
            try:
                sql_plan = generate_structured(
                    handle,
                    instructions=instructions,
                    contents=contents,
                    output_model=SQLPlan,
                )
                if audit_context:
                    write_sql_audit(
                        event="sql_candidate",
                        request_id=audit_context["request_id"],
                        question=audit_context["question"],
                        sql=sql_plan.sql,
                        parameters={
                            parameter.name: parameter.value
                            for parameter in sql_plan.parameters
                        },
                        attempt=attempt + 1,
                        explanation=sql_plan.explanation,
                    )
                validate_generated_sql(analysis_plan, sql_plan, data)
                return sql_plan
            except (ValidationError, ValueError) as exc:
                if sql_plan is not None and audit_context:
                    write_sql_audit(
                        event="sql_validation_failed",
                        request_id=audit_context["request_id"],
                        question=audit_context["question"],
                        sql=sql_plan.sql,
                        parameters={
                            parameter.name: parameter.value
                            for parameter in sql_plan.parameters
                        },
                        attempt=attempt + 1,
                        explanation=sql_plan.explanation,
                        details={"error": str(exc)},
                    )
                if sql_plan is not None:
                    logger.debug(
                        "Generated SQLPlan attempt %s failed validation: %s; plan=%s",
                        attempt + 1,
                        exc,
                        sql_plan.model_dump_json(),
                    )
                if attempt == max_attempts - 1:
                    raise
                required_filter_checklist = [
                    condition.model_dump(mode="json")
                    for condition in analysis_plan.filters
                ]
                default_filter_checklist = {
                    source: [
                        condition.model_dump(mode="json")
                        for condition in default_business_filters(
                            analysis_plan,
                            source,
                            data,
                        )
                    ]
                    for source in _required_tables(analysis_plan, data)
                }
                default_filter_checklist = {
                    source: conditions
                    for source, conditions in default_filter_checklist.items()
                    if conditions
                }
                time_range_checklist = (
                    analysis_plan.time_range.model_dump(mode="json")
                    if analysis_plan.time_range
                    else None
                )
                contents = (
                    "Validated AnalysisPlan and metadata:\n"
                    f"{json.dumps(generator_input, ensure_ascii=False, indent=2)}\n\n"
                    f"Previous SQLPlan was invalid: {exc}\n"
                    "Mandatory user-filter checklist (every item must be "
                    "represented exactly in the regenerated SQL):\n"
                    f"{json.dumps(required_filter_checklist, ensure_ascii=False, indent=2)}\n"
                    "Mandatory default business-filter checklist (every item "
                    "must be represented exactly; these are resolved defaults, "
                    "not optional suggestions):\n"
                    f"{json.dumps(default_filter_checklist, ensure_ascii=False, indent=2)}\n"
                    "Mandatory time-range checklist:\n"
                    f"{json.dumps(time_range_checklist, ensure_ascii=False, indent=2)}\n"
                    "Regenerate the complete SQLPlan while preserving the AnalysisPlan. "
                    "Do not add tables, metrics, dimensions, or filters beyond "
                    "the AnalysisPlan and resolved default business filters."
                )
    finally:
        close_ai_client(handle)

    raise RuntimeError("Could not generate SQLPlan")
