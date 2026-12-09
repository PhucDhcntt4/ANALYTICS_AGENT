"""Validate compiler output against an approved AnalysisPlan."""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Iterable

import sqlglot
from sqlglot import exp

from .analysis_plan import AnalysisPlan, FilterCondition
from .analysis_validator import validate_analysis_plan
from .bigquery_runtime import bigquery_dataset_id, check_bigquery_sql
from .semantic import catalog
from .sql_plan import SQLPlan, validate_sql_plan_contract
from .structured_sql_compiler import compile_plan
from .semantic_resolver import default_business_filters


class SQLGenerationError(ValueError):
    """Generated SQL does not implement the validated AnalysisPlan."""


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


__all__ = ["SQLGenerationError", "validate_generated_sql"]

