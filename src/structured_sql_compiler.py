"""Deterministic SQL compiler for structured customer analysis plans."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .analysis_plan import AnalysisPlan, FilterCondition
from .sql_plan import SQLParameter, SQLPlan
from .analysis_validator import validate_analysis_plan
from .semantic_resolver import (
    _merge_filters,
    default_business_filters,
    has_scope_specific_defaults,
    normalized_parameter,
    scoped_filters,
    time_filters,
)


_TYPE_MAP = {
    "STRING": "string",
    "TEXT": "string",
    "VARCHAR": "string",
    "INTEGER": "integer",
    "INT64": "integer",
    "BIGINT": "integer",
    "INT": "integer",
    "NUMERIC": "decimal",
    "DECIMAL": "decimal",
    "BIGNUMERIC": "decimal",
    "FLOAT": "decimal",
    "FLOAT64": "decimal",
    "DATE": "date",
    "DATETIME": "datetime",
    "TIMESTAMP": "timestamp",
    "TIMESTAMPTZ": "timestamp",
    "BOOL": "boolean",
    "BOOLEAN": "boolean",
}


def _safe_name(value: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9_]", "_", value)
    normalized = re.sub(r"_+", "_", normalized).strip("_")
    return normalized or "value"


def _string_value(value: Any, data_type: str) -> str:
    if data_type == "boolean":
        return "true" if bool(value) else "false"
    return str(value)


@dataclass
class _ParameterBuilder:
    metadata: dict[str, Any]
    parameters: list[SQLParameter] = field(default_factory=list)
    cache: dict[tuple[str, str, str], str] = field(default_factory=dict)

    def add(self, reference: str, value: Any) -> str:
        table_name, column_name = reference.split(".", 1)
        raw_type = str(
            self.metadata["tables"][table_name]["columns"][column_name][
                "data_type"
            ]
        ).upper()
        data_type = _TYPE_MAP[raw_type]
        rendered = normalized_parameter(value, raw_type, self.metadata["business"]["timezone"])
        key = (reference, rendered, data_type)
        if key in self.cache:
            return self.cache[key]
        name = f"{_safe_name(column_name)}_{len(self.parameters) + 1}"
        self.parameters.append(
            SQLParameter(
                name=name,
                value=rendered,
                data_type=data_type,
            )
        )
        self.cache[key] = name
        return name


def _column_sql(reference: str, alias: str) -> str:
    return f"{alias}.{reference.split('.', 1)[1]}"


def _condition_sql(
    condition: FilterCondition,
    *,
    table_alias: str,
    parameters: _ParameterBuilder,
    metadata: dict[str, Any],
) -> str:
    column = _column_sql(condition.field, table_alias)
    operator = condition.operator
    if operator == "is_null":
        return f"{column} IS NULL"
    if operator == "is_not_null":
        return f"{column} IS NOT NULL"

    values = (
        condition.value
        if isinstance(condition.value, list)
        else [condition.value]
    )
    placeholders = [
        f"@{parameters.add(condition.field, value)}"
        for value in values
    ]

    if operator in {"in", "not_in"}:
        keyword = "IN" if operator == "in" else "NOT IN"
        return f"{column} {keyword} ({', '.join(placeholders)})"
    if operator == "between":
        return f"{column} BETWEEN {placeholders[0]} AND {placeholders[1]}"
    if operator == "contains":
        return f"STRPOS(LOWER({column}), LOWER({placeholders[0]})) > 0"

    sql_operator = {
        "eq": "=",
        "ne": "!=",
        "gt": ">",
        "gte": ">=",
        "lt": "<",
        "lte": "<=",
    }[operator]
    expression = f"{column} {sql_operator} {placeholders[0]}"
    rule = metadata.get("filter_rules", {}).get(condition.field, {})
    if rule.get("null_as") is False:
        expression = f"COALESCE({column}, FALSE) {sql_operator} {placeholders[0]}"
    return expression


def _filters_sql(
    filters: list[FilterCondition],
    *,
    table_alias: str,
    parameters: _ParameterBuilder,
    metadata: dict[str, Any],
) -> str:
    if not filters:
        return "TRUE"
    return " AND ".join(
        f"({_condition_sql(condition, table_alias=table_alias, parameters=parameters, metadata=metadata)})"
        for condition in filters
    )


def _calculation_sql(
    operation: str,
    field_reference: str,
    predicate: str,
) -> str:
    field_sql = _column_sql(field_reference, "oi")
    if operation == "sum":
        if predicate == "TRUE":
            return f"SUM(COALESCE({field_sql}, 0))"
        return f"SUM(IF({predicate}, {field_sql}, 0))"
    if operation == "count":
        return f"COUNTIF({predicate} AND {field_sql} IS NOT NULL)"
    if operation == "count_distinct":
        return f"COUNT(DISTINCT IF({predicate}, {field_sql}, NULL))"
    if operation == "min":
        return f"MIN(IF({predicate}, {field_sql}, NULL))"
    if operation == "max":
        return f"MAX(IF({predicate}, {field_sql}, NULL))"
    if operation == "avg":
        return f"AVG(IF({predicate}, {field_sql}, NULL))"
    raise ValueError(f"Unsupported calculation operation: {operation}")


def _required_filters(plan, metadata):
    return [FilterCondition.model_validate(f) for name in plan.concepts
            if metadata["business_concepts"][name].get("type") == "filter"
            for f in metadata["business_concepts"][name].get("required_filters", [])]


def _presence_sql(plan, metadata, alias="c"):
    conditions = []
    for name in plan.concepts:
        concept = metadata["business_concepts"][name]
        if concept.get("type") != "field_presence":
            continue
        field = _column_sql(concept["field"], alias)
        predicate = f"NULLIF(TRIM(CAST({field} AS STRING)), '') IS NOT NULL"
        if concept.get("presence", "present") == "missing":
            predicate = f"NOT ({predicate})"
        conditions.append(predicate)
    return conditions


def _metric_sql(metric, plan, metadata, parameters, common=None):
    spec = metadata["metrics"][metric.name]
    definition = spec.get("compiler")
    if not definition:
        raise ValueError(f"Metric {metric.name} does not have a deterministic aggregate definition")
    conditions = scoped_filters(plan, metric.scope, [], None, spec["source"], metadata)
    conditions = _merge_filters(
        default_business_filters(plan, spec["source"], metadata, local_filters=conditions),
        conditions,
    )
    if definition.get("concept"):
        conditions = _merge_filters(conditions, [FilterCondition.model_validate(f) for f in metadata["business_concepts"][definition["concept"]]["required_filters"]])
    conditions = _merge_filters((common or []) if not metric.scope else [], conditions)
    predicate = _filters_sql(conditions, table_alias="oi", parameters=parameters, metadata=metadata)
    if definition.get("type") == "ratio":
        numerator = definition["numerator"]
        denominator = definition["denominator"]
        numerator_sql = _calculation_sql(
            numerator["operation"], numerator["field"], predicate
        )
        denominator_sql = _calculation_sql(
            denominator["operation"], denominator["field"], predicate
        )
        return f"SAFE_DIVIDE({numerator_sql}, {denominator_sql})"
    return _calculation_sql(definition["operation"], definition["field"], predicate)


def _calc_sql(calc, plan, metadata, parameters, common=None):
    source = calc.field.split('.')[0]
    local = scoped_filters(plan, calc.scope, calc.filters, calc.event_type, source, metadata)
    filters = _merge_filters(
        default_business_filters(plan, source, metadata, local_filters=local),
        (common or []) if not (calc.scope or calc.event_type) else [],
        local,
    )
    predicate = _filters_sql(filters, table_alias="oi", parameters=parameters, metadata=metadata)
    expression = _calculation_sql(calc.operation, calc.field, predicate)
    if calc.output_type == "date":
        table, col = calc.field.split('.')
        dtype = metadata['tables'][table]['columns'][col]['data_type'].upper()
        if dtype in {'TIMESTAMP','TIMESTAMPTZ'}:
            expression = f"DATE({expression}, '{metadata['business']['timezone']}')"
        elif dtype == 'DATETIME':
            expression = f"DATE({expression})"
    return expression


def _order_limit(plan):
    order = "\nORDER BY " + ", ".join(f"{s.field} {s.direction.upper()}" for s in plan.sort) if plan.sort else ""
    limit = f"\nLIMIT {plan.limit}" if plan.limit else ""
    return order + limit


def _is_duplicated_time_range_filter(condition, time_range) -> bool:
    """Detect Planner filters that merely repeat the typed report range.

    Comparison queries intentionally read one or more periods before the
    visible report start so that the first output row has a real baseline.
    Keeping a duplicated ``>= report_start`` filter would silently remove that
    baseline and turn January's previous value into zero.
    """

    if not time_range or condition.field != time_range.field:
        return False

    def normalized(value):
        return str(value).strip().replace(" ", "T").replace("Z", "+00:00")

    return (
        condition.operator == "gte"
        and normalized(condition.value) == normalized(time_range.start)
    ) or (
        condition.operator == "lt"
        and normalized(condition.value) == normalized(time_range.end)
    )


def can_compile_customer_plan(plan, metadata):
    if plan.status != "analysis" or plan.entity != "customer" or plan.comparison or plan.time_range:
        return False
    if any(d.field.split('.')[0] != 'customers' or d.time_grain for d in plan.dimensions):
        return False
    if not any(d.field == 'customers.id' for d in plan.dimensions):
        return False  # customer-grain list must expose the key
    if any(f.field.split('.')[0] != 'customers' for f in plan.filters):
        return False
    if any(e.source != 'order_items' for e in plan.event_conditions):
        return False
    if any(c.field.split('.')[0] != 'order_items' for c in plan.calculations):
        return False
    for name in plan.concepts:
        concept = metadata['business_concepts'][name]
        if concept.get('type') == 'field_presence' and concept['field'].split('.')[0] == 'customers':
            continue
        if concept.get('type') == 'filter':
            sources = {
                item['field'].split('.')[0]
                for item in concept.get('required_filters', [])
            }
            if not sources.issubset({'customers', 'order_items'}):
                return False
            # A fact-level concept needs a fact request to which its predicate
            # can be applied. Customer-level concepts can filter customers
            # directly even when the report only returns customer columns.
            if 'order_items' in sources and not (
                plan.metrics or plan.calculations or plan.event_conditions
            ):
                return False
            continue
        return False
    if any((m.alias or m.name).casefold() == 'customer_id' for m in plan.metrics) or any(c.alias.casefold() == 'customer_id' for c in plan.calculations):
        return False
    return all(metadata['metrics'][m.name]['source'] == 'order_items' and metadata['metrics'][m.name].get('compiler') for m in plan.metrics)


def compile_customer_plan(plan, metadata, dataset):
    validate_analysis_plan(plan, metadata)
    if not can_compile_customer_plan(plan, metadata):
        return None
    parameters = _ParameterBuilder(metadata)
    facts = ['oi.id AS customer_id']
    outputs = [f"c.{d.field.split('.')[1]} AS {d.alias or d.field.split('.')[1]}" for d in plan.dimensions]
    required = _required_filters(plan, metadata)
    customer_required = [
        condition
        for condition in required
        if condition.field.startswith('customers.')
    ]
    fact_required = [
        condition
        for condition in required
        if condition.field.startswith('order_items.')
    ]
    customer_required = _merge_filters(
        customer_required,
        default_business_filters(plan, "customers", metadata),
    )
    # Fact defaults are resolved for each calculation/event below.
    customer_filters = _merge_filters(plan.filters, customer_required)
    filters = [
        _filters_sql(
            customer_filters,
            table_alias='c',
            parameters=parameters,
            metadata=metadata,
        ),
        *_presence_sql(plan, metadata),
    ]
    for m in plan.metrics:
        alias = m.alias or m.name
        facts.append(f"{_metric_sql(m, plan, metadata, parameters, fact_required)} AS {alias}")
        outputs.append(f"COALESCE(f.{alias}, 0) AS {alias}")
    for c in plan.calculations:
        facts.append(f"{_calc_sql(c, plan, metadata, parameters, fact_required)} AS {c.alias}")
        value = f"COALESCE(f.{c.alias}, 0)" if c.operation in {'sum','count','count_distinct'} else f"f.{c.alias}"
        outputs.append(f"{value} AS {c.alias}")
    flags = {}
    for e in plan.event_conditions:
        local = scoped_filters(plan, e.scope, e.filters, e.event_type, e.source, metadata)
        predicate = _filters_sql(
            _merge_filters(
                default_business_filters(plan, e.source, metadata, local_filters=local),
                local,
            ),
            table_alias='oi', parameters=parameters, metadata=metadata,
        )
        facts.append(f"COUNTIF({predicate}) > 0 AS {e.name}")
        flags[e.name] = f"COALESCE(f.{e.name}, FALSE) IS {'TRUE' if e.quantifier == 'exists' else 'FALSE'}"
    grouped = {name for group in plan.event_any_groups for name in group}
    filters.extend(flags[name] for name in flags if name not in grouped)
    filters.extend('('+' OR '.join(flags[name] for name in group)+')' for group in plan.event_any_groups)
    if len(facts) > 1:
        prefix = 'WITH fact_by_customer AS (\n  SELECT ' + ',\n    '.join(facts) + f'\n  FROM {dataset}.order_items AS oi\n  GROUP BY oi.id\n)\n'
        join = '\nLEFT JOIN fact_by_customer AS f ON f.customer_id = c.id'
    else:
        prefix = join = ''
    sql = prefix + 'SELECT\n  ' + ',\n  '.join(outputs) + f'\nFROM {dataset}.customers AS c' + join + '\nWHERE ' + '\n  AND '.join(f'({f})' for f in filters) + _order_limit(plan)
    return SQLPlan(status='sql', sql=sql, parameters=parameters.parameters, clarification='', explanation='Deterministic customer grain; scoped metrics and independent event flags.')


def _dimension_sql(d, metadata, filters=None, table_aliases=None):
    table,col=d.field.split('.')
    aliases = table_aliases or {}
    alias=aliases.get(table, 'oi' if table=='order_items' else 'c')
    value=f'{alias}.{col}'
    # One business platform may be represented by multiple physical values.
    # Use catalog-driven grouping for platform outputs only; ordinary store
    # reports continue to expose every physical store independently.
    store_dimension = metadata.get('dimensions', {}).get('store', {})
    dimension_alias = (d.alias or '').casefold()
    platform_output = any(
        token in dimension_alias
        for token in ('san', 'sàn', 'platform', 'nen_tang', 'nền_tảng')
    )
    value_groups = store_dimension.get('value_groups', {})
    selected_values = set()
    for condition in filters or []:
        if condition.field != d.field or condition.operator not in {'eq', 'in'}:
            continue
        raw = condition.value if isinstance(condition.value, list) else [condition.value]
        selected_values.update(str(item) for item in raw)
    grouped_values = {
        str(raw)
        for raw_values in value_groups.values()
        for raw in raw_values
    }
    # A filter made entirely from catalog platform members is an equally
    # strong signal as the output alias. This keeps grouping metadata-driven
    # even when the LLM names the result simply `cua_hang`.
    platform_output = platform_output or bool(
        selected_values and selected_values.issubset(grouped_values)
    )
    if d.field == store_dimension.get('field') and platform_output and value_groups:
        branches = []
        for label, raw_values in value_groups.items():
            escaped_label = str(label).replace("'", "''")
            escaped_values = ", ".join(
                "'" + str(raw).replace("'", "''") + "'"
                for raw in raw_values
            )
            branches.append(
                f"WHEN {value} IN ({escaped_values}) THEN '{escaped_label}'"
            )
        value = 'CASE ' + ' '.join(branches) + f' ELSE {value} END'
    if d.time_grain:
        dtype=metadata['tables'][table]['columns'][col]['data_type'].upper()
        if dtype in {'TIMESTAMP','TIMESTAMPTZ'}:
            value=f"DATE({value}, '{metadata['business']['timezone']}')"
        elif dtype=='DATETIME':
            value=f'DATE({value})'
        if d.time_grain!='day':
            grain='WEEK(MONDAY)' if d.time_grain=='week' else d.time_grain.upper()
            value=f'DATE_TRUNC({value}, {grain})'
    return value


def compile_first_event_count_plan(plan, metadata, dataset):
    """Compile catalog-declared first-event cohorts deterministically.

    The event population is built over the complete fact history.  Only after
    selecting the first event per customer do we apply the report period and
    cohort dimensions/filters.  This distinction is essential for metrics
    such as ``new_customer_count``: filtering facts to 2025 before finding the
    first order would incorrectly classify returning customers as new.
    """

    validate_analysis_plan(plan, metadata)
    if (
        plan.status != "analysis"
        or plan.entity != "customer"
        or len(plan.metrics) != 1
        or plan.calculations
        or plan.event_conditions
        or plan.event_any_groups
        or plan.comparison
    ):
        return None

    metric = plan.metrics[0]
    metric_spec = metadata["metrics"][metric.name]
    compiler = metric_spec.get("compiler", {})
    if compiler.get("type") != "first_event_count":
        return None

    concept_name = compiler.get("concept")
    concept = metadata.get("business_concepts", {}).get(concept_name, {})
    if concept.get("type") != "first_event" or concept_name not in plan.concepts:
        return None

    source = metric_spec["source"]
    if source != "order_items":
        return None
    if any(d.field.split(".", 1)[0] not in {source, "customers"} for d in plan.dimensions):
        return None
    if any(f.field.split(".", 1)[0] not in {source, "customers"} for f in plan.filters):
        return None

    scopes = {scope.name: scope for scope in plan.scopes}
    scope = scopes.get(metric.scope) if metric.scope else None
    if metric.scope and scope is None:
        return None
    if scope and scope.source != source:
        return None

    customer_key = concept["customer_key"]
    event_key = concept["event_key"]
    event_time = concept["event_time"]
    if any(ref.split(".", 1)[0] != source for ref in (customer_key, event_key, event_time)):
        return None

    parameters = _ParameterBuilder(metadata)
    population_filters = [
        FilterCondition.model_validate(raw)
        for raw in concept.get("required_filters", [])
    ]
    population_filters = _merge_filters(
        population_filters,
        default_business_filters(plan, source, metadata),
    )

    # Scope predicates describe the selected first event, not the history used
    # to discover that event.  A global report range has the same cohort role.
    cohort_filters = list(scope.filters if scope else [])
    if scope and scope.time_range:
        cohort_filters = _merge_filters(cohort_filters, time_filters(scope.time_range))
    cohort_filters = _merge_filters(
        cohort_filters,
        [f for f in plan.filters if f.field.startswith(f"{source}.")],
        time_filters(plan.time_range),
    )
    customer_filters = [
        f for f in plan.filters if f.field.startswith("customers.")
    ]
    customer_filters = _merge_filters(
        customer_filters,
        default_business_filters(plan, "customers", metadata),
    )

    projected_fields = {
        d.field
        for d in plan.dimensions
        if d.field.startswith(f"{source}.")
    }
    projected_fields.update(
        f.field for f in cohort_filters if f.field.startswith(f"{source}.")
    )
    projected_fields.difference_update({customer_key, event_key, event_time})

    event_time_column = event_time.split(".", 1)[1]
    event_key_column = event_key.split(".", 1)[1]
    customer_key_column = customer_key.split(".", 1)[1]
    projections = [
        f"oi.{customer_key_column} AS customer_id",
        f"oi.{event_key_column} AS event_id",
        f"MIN(oi.{event_time_column}) AS {event_time_column}",
    ]
    for reference in sorted(projected_fields):
        column = reference.split(".", 1)[1]
        projections.append(
            "ARRAY_AGG("
            f"oi.{column} IGNORE NULLS ORDER BY oi.{event_time_column} "
            f"LIMIT 1)[SAFE_OFFSET(0)] AS {column}"
        )

    population_sql = _filters_sql(
        population_filters,
        table_alias="oi",
        parameters=parameters,
        metadata=metadata,
    )
    cohort_sql = _filters_sql(
        cohort_filters,
        table_alias="fo",
        parameters=parameters,
        metadata=metadata,
    )
    customer_sql = _filters_sql(
        customer_filters,
        table_alias="c",
        parameters=parameters,
        metadata=metadata,
    )

    dimension_aliases = [
        dimension.alias or dimension.field.split(".", 1)[1]
        for dimension in plan.dimensions
    ]
    dimension_sql = [
        _dimension_sql(
            dimension,
            metadata,
            cohort_filters,
            table_aliases={source: "fo", "customers": "c"},
        )
        for dimension in plan.dimensions
    ]
    selected_dimensions = [
        f"{expression} AS {alias}"
        for expression, alias in zip(dimension_sql, dimension_aliases)
    ]
    metric_alias = metric.alias or metric.name
    select_items = [
        *selected_dimensions,
        f"COUNT(DISTINCT c.id) AS {metric_alias}",
    ]
    group_by = (
        "\nGROUP BY " + ", ".join(dimension_aliases)
        if dimension_aliases
        else ""
    )
    prefix = (
        "WITH valid_events AS (\n"
        "  SELECT\n    "
        + ",\n    ".join(projections)
        + f"\n  FROM {dataset}.{source} AS oi"
        + f"\n  WHERE {population_sql}"
        + f"\n  GROUP BY oi.{customer_key_column}, oi.{event_key_column}"
        + "\n),\nfirst_events AS (\n"
        "  SELECT *\n"
        "  FROM valid_events\n"
        "  QUALIFY ROW_NUMBER() OVER ("
        f"PARTITION BY customer_id ORDER BY {event_time_column}, event_id) = 1\n"
        ")"
    )
    cohort_query = (
        "SELECT\n  "
        + ",\n  ".join(select_items)
        + f"\nFROM first_events AS fo\nJOIN {dataset}.customers AS c ON c.id = fo.customer_id"
        + f"\nWHERE ({cohort_sql}) AND ({customer_sql})"
        + group_by
    )

    # When a catalog dimension maps several physical values to a fixed set of
    # business labels, preserve requested labels that have zero matching rows.
    # This makes a request for Shopee/TikTok/Lazada/Tiki return all four groups,
    # including ``Tiki = 0``, instead of silently omitting the empty group.
    zero_fill_labels = []
    if len(plan.dimensions) == 1:
        dimension = plan.dimensions[0]
        store_dimension = metadata.get("dimensions", {}).get("store", {})
        if dimension.field == store_dimension.get("field"):
            selected_values = set()
            for condition in cohort_filters:
                if condition.field != dimension.field or condition.operator not in {"eq", "in"}:
                    continue
                values = condition.value if isinstance(condition.value, list) else [condition.value]
                selected_values.update(str(value) for value in values)
            for label, raw_values in store_dimension.get("value_groups", {}).items():
                if selected_values.intersection(str(value) for value in raw_values):
                    zero_fill_labels.append(str(label))

    if zero_fill_labels:
        dimension_alias = dimension_aliases[0]
        labels = ", ".join(
            "'" + label.replace("'", "''") + "'"
            for label in zero_fill_labels
        )
        sql = (
            prefix
            + ",\ncohort_counts AS (\n"
            + cohort_query
            + "\n),\ndimension_values AS (\n"
            + f"  SELECT {dimension_alias} FROM UNNEST([{labels}]) AS {dimension_alias}\n"
            + ")\nSELECT\n"
            + f"  dv.{dimension_alias} AS {dimension_alias},\n"
            + f"  COALESCE(cc.{metric_alias}, 0) AS {metric_alias}\n"
            + "FROM dimension_values AS dv\n"
            + "LEFT JOIN cohort_counts AS cc "
            + f"ON cc.{dimension_alias} = dv.{dimension_alias}"
            + _order_limit(plan)
        )
    else:
        sql = prefix + "\n" + cohort_query + _order_limit(plan)
    return SQLPlan(
        status="sql",
        sql=sql,
        parameters=parameters.parameters,
        clarification="",
        explanation=(
            "Deterministic first-event cohort: discover each customer's first "
            "event over full history, then apply the report period and cohort filters."
        ),
    )


def compile_aggregate_plan(plan, metadata, dataset):
    """Generic aggregation/share and complete monthly comparison. Fail closed for unsupported features."""
    validate_analysis_plan(plan, metadata)
    if plan.entity not in {'sales','order'} or plan.event_conditions or plan.event_any_groups or not (plan.metrics or plan.calculations):
        return None
    if any(metadata['business_concepts'][n].get('type') not in {'filter','field_presence'} for n in plan.concepts):
        return None
    if any(m.scope for m in plan.metrics) or any(c.scope for c in plan.calculations):
        return None
    if any(c.field.split('.')[0]!='order_items' for c in plan.calculations):
        return None
    share = 'revenue_contribution_pct'
    if any(metadata['metrics'][m.name]['source']!='order_items' or (m.name!=share and not metadata['metrics'][m.name].get('compiler')) for m in plan.metrics):
        return None
    parameters=_ParameterBuilder(metadata)
    common=_merge_filters(
        _required_filters(plan,metadata),
        default_business_filters(plan, "order_items", metadata),
    )
    # Global concepts/filters restrict population; scoped metric predicates stay local.
    fact_filters=[f for f in [*plan.filters,*common] if f.field.split('.')[0]=='order_items']
    if plan.comparison:
        fact_filters = [
            condition
            for condition in fact_filters
            if not _is_duplicated_time_range_filter(
                condition,
                plan.time_range,
            )
        ]
    customer_filters=[f for f in [*plan.filters,*common] if f.field.split('.')[0]=='customers']
    presence=_presence_sql(plan,metadata)
    customer_referenced = (
        plan.entity == "customer"
        or bool(customer_filters)
        or bool(presence)
        or any(d.field.startswith('customers.') for d in plan.dimensions)
    )
    if customer_referenced:
        customer_filters = _merge_filters(
            customer_filters,
            default_business_filters(plan, "customers", metadata),
        )
    needs_customer=bool(customer_filters or presence or any(d.field.startswith('customers.') for d in plan.dimensions))
    from_sql=f'FROM {dataset}.order_items AS oi'+(f' JOIN {dataset}.customers AS c ON oi.id = c.id' if needs_customer else '')
    where=[_filters_sql(fact_filters,table_alias='oi',parameters=parameters,metadata=metadata)]
    if needs_customer: where += [_filters_sql(customer_filters,table_alias='c',parameters=parameters,metadata=metadata),*presence]
    dims=[d.alias or d.field.split('.')[-1] for d in plan.dimensions]
    dim_sql=[
        f'{_dimension_sql(d, metadata, plan.filters)} AS {alias}'
        for d, alias in zip(plan.dimensions, dims)
    ]
    metric_sql=[]
    for m in plan.metrics:
        if m.name==share:
            # Catalog-defined denominator: all output groups before LIMIT.
            expression=metadata['metrics'][m.name]['expression']
        else: expression=_metric_sql(m,plan,metadata,parameters)
        metric_sql.append(f'{expression} AS {m.alias or m.name}')
    metric_sql += [f'{_calc_sql(c,plan,metadata,parameters)} AS {c.alias}' for c in plan.calculations]
    group='\nGROUP BY '+', '.join(dims) if dims else ''
    if not plan.comparison:
        if plan.time_range:
            if not plan.time_range.field.startswith('order_items.'): return None
            where.append(_filters_sql(time_filters(plan.time_range),table_alias='oi',parameters=parameters,metadata=metadata))
        sql='SELECT '+',\n  '.join(dim_sql+metric_sql)+'\n'+from_sql+'\nWHERE '+' AND '.join(f'({w})' for w in where)+group+_order_limit(plan)
        return SQLPlan(status='sql',sql=sql,parameters=parameters.parameters,clarification='',explanation='Deterministic grouped aggregation; share denominator is all groups in report scope.')
    # Monthly comparisons support one additive metric, one monthly time
    # dimension and optional categorical dimensions.  Keeping this in the
    # deterministic compiler prevents flexible SQL from accidentally shifting
    # timestamps twice or comparing one channel against another.
    comp=plan.comparison
    time_dimensions = [d for d in plan.dimensions if d.time_grain]
    categorical_dimensions = [d for d in plan.dimensions if not d.time_grain]
    if (len(plan.metrics)!=1 or plan.calculations
            or len(time_dimensions)!=1
            or time_dimensions[0].time_grain!='month'
            or any(d.field.split('.')[0] != 'order_items'
                   for d in categorical_dimensions)
            or not plan.time_range
            or comp.mode not in {'previous_period','year_over_year'}):
        return None
    metric=plan.metrics[0]; spec=metadata['metrics'][metric.name].get('compiler',{})
    if (metric.name!=comp.metric or spec.get('operation')!='sum'
            or plan.time_range.field!=time_dimensions[0].field):
        return None
    from datetime import date
    from calendar import monthrange
    start=date.fromisoformat(plan.time_range.start[:10]); end=date.fromisoformat(plan.time_range.end[:10])
    if start.day!=1 or end.day!=1 or any(len(v)>10 and v[11:19]!='00:00:00' for v in (plan.time_range.start,plan.time_range.end)):
        return None
    offset=1 if comp.mode=='previous_period' else 12
    previous_index=start.year*12+start.month-1-offset
    prior=date(previous_index//12,previous_index%12+1,1)
    field=plan.time_range.field
    prior_param=parameters.add(field,prior.isoformat());end_param=parameters.add(field,plan.time_range.end)
    where.append(f'{_column_sql(field,"oi")} >= @{prior_param} AND {_column_sql(field,"oi")} < @{end_param}')
    # Use calendar dates as typed DATE params via separate calendar CTE bounds.
    # TIMESTAMP params already represent the business timezone.
    date_start=parameters.add(field,plan.time_range.start)
    timezone=metadata['business']['timezone']
    month = time_dimensions[0].alias or time_dimensions[0].field.split('.')[-1]
    categorical_aliases = [
        dimension.alias or dimension.field.split('.')[-1]
        for dimension in categorical_dimensions
    ]
    alias=metric.alias or metric.name
    dtype=metadata['tables']['order_items']['columns'][field.split('.')[1]]['data_type'].upper()
    def date_param(param): return f"DATE(@{param}, '{timezone}')" if dtype in {'TIMESTAMP','TIMESTAMPTZ'} else f'DATE(@{param})'
    baseline=date_param(prior_param); finish=date_param(end_param); report_start=date_param(date_start)
    outputs=[month,*categorical_aliases,alias,f'previous_value AS {alias}_previous']
    if comp.include_absolute_change: outputs.append(f'{alias} - previous_value AS {alias}_change')
    if comp.include_percentage_change: outputs.append(f'100 * SAFE_DIVIDE({alias} - previous_value, previous_value) AS {alias}_change_pct')
    monthly = (
        'monthly AS (SELECT ' + ', '.join(dim_sql + metric_sql) + ' '
        + from_sql + ' WHERE '
        + ' AND '.join(f'({item})' for item in where) + group + ')'
    )
    if categorical_aliases:
        dimension_list = ', '.join(categorical_aliases)
        using_columns = ', '.join([month, *categorical_aliases])
        scaffold_columns = ', '.join(
            [f'calendar.{month}', *[f'dv.{name}' for name in categorical_aliases]]
        )
        filled_columns = ', '.join(
            [f'scaffold.{month}', *[f'scaffold.{name}' for name in categorical_aliases]]
        )
        partition = 'PARTITION BY ' + dimension_list + ' '
        scaffold = (
            f'dimension_values AS (SELECT DISTINCT {dimension_list} FROM monthly),\n'
            f'scaffold AS (SELECT {scaffold_columns} FROM calendar '
            'CROSS JOIN dimension_values AS dv),\n'
        )
        filled = (
            f'filled AS (SELECT {filled_columns}, '
            f'COALESCE(monthly.{alias}, 0) AS {alias} FROM scaffold '
            f'LEFT JOIN monthly USING ({using_columns}))'
        )
    else:
        scaffold = ''
        partition = ''
        filled = (
            f'filled AS (SELECT calendar.{month}, '
            f'COALESCE(monthly.{alias}, 0) AS {alias} FROM calendar '
            f'LEFT JOIN monthly USING ({month}))'
        )
    sql=(f'WITH calendar AS (SELECT {month} FROM UNNEST(GENERATE_DATE_ARRAY({baseline}, DATE_SUB({finish}, INTERVAL 1 MONTH), INTERVAL 1 MONTH)) AS {month}),\n'
         + monthly + ',\n' + scaffold + filled + ',\n'
         +f'compared AS (SELECT {month}'
         + ''.join(f', {name}' for name in categorical_aliases)
         +f', {alias}, LAG({alias}, {offset}) OVER ({partition}ORDER BY {month}) AS previous_value FROM filled)\n'
         +'SELECT '+', '.join(outputs)+f' FROM compared WHERE {month} >= {report_start}'+(_order_limit(plan) if plan.sort else f' ORDER BY {month} ASC'+''.join(f', {name} ASC' for name in categorical_aliases)+(f' LIMIT {plan.limit}' if plan.limit else '')))
    return SQLPlan(status='sql',sql=sql,parameters=parameters.parameters,clarification='',explanation='Deterministic monthly comparison with complete calendar and prior-period baseline.')


def compile_monthly_ecommerce_customer_report(plan, metadata, dataset):
    """Compile the catalog-defined monthly ecommerce customer cohort report.

    The implementation is deliberately deterministic: it creates one row per
    customer/month first and only then calculates the requested count columns.
    This prevents line-item duplication from changing customer counts.
    """

    validate_analysis_plan(plan, metadata)
    matching = [
        metric
        for metric in plan.metrics
        if metadata["metrics"][metric.name]
        .get("compiler", {})
        .get("type")
        == "monthly_ecommerce_customer_report"
    ]
    if len(plan.metrics) != 1 or len(matching) != 1:
        return None
    # The semantic planner may explicitly repeat the canonical predicates
    # already owned by this catalog metric. Treat only those exact predicates
    # and the matching valid-sale concept as idempotent. Any additional user
    # filter still falls back to flexible SQL instead of being silently lost.
    canonical_filters = {
        ("order_items.order_source", "eq", "sale"),
        ("order_items.kenh", "eq", "Ecom"),
        ("order_items.loai_don", "eq", "Bán"),
    }
    def is_canonical_filter(condition):
        # The planner may repeat the same half-open reporting range as a
        # BETWEEN filter as well as time_range. It is idempotent and already
        # represented by this deterministic compiler.
        if isinstance(condition.value, list):
            return bool(
                plan.time_range
                and condition.field == plan.time_range.field
                and condition.operator == "between"
                and condition.value
                == [plan.time_range.start, plan.time_range.end]
            )
        # Other scalar filters are accepted only when they exactly repeat the
        # catalog metric's canonical predicates.
        if condition.value is None:
            return False
        return (
            condition.field,
            condition.operator,
            condition.value,
        ) in canonical_filters

    has_only_canonical_filters = all(
        is_canonical_filter(condition) for condition in plan.filters
    )
    has_only_canonical_concepts = set(plan.concepts) <= {"valid_sale"}
    if (
        plan.status != "analysis"
        or plan.entity != "customer"
        or not plan.time_range
        or plan.time_range.field != "order_items.ngay_gio_don"
        or not has_only_canonical_filters
        or not has_only_canonical_concepts
        or plan.scopes
        or plan.event_conditions
        or plan.event_any_groups
        or plan.calculations
        or plan.comparison
        or plan.limit
    ):
        return None
    if len(plan.dimensions) != 1:
        return None
    dimension = plan.dimensions[0]
    if (
        dimension.field != "order_items.ngay_gio_don"
        or dimension.time_grain != "month"
        or (dimension.alias or "period_month") != "period_month"
    ):
        return None

    timezone = metadata["business"]["timezone"]
    parameters = _ParameterBuilder(metadata)
    start = parameters.add("order_items.ngay_gio_don", plan.time_range.start)
    end = parameters.add("order_items.ngay_gio_don", plan.time_range.end)
    sale = parameters.add("order_items.loai_don", "Bán")
    wholesale = parameters.add("order_items.is_ban_si", True)
    sale_source = parameters.add("order_items.order_source", "sale")
    ecommerce = parameters.add("order_items.kenh", "Ecom")
    pos_source = parameters.add("order_items.order_source", "pos")
    offline = parameters.add("order_items.kenh", "Offline")
    online = parameters.add("order_items.kenh", "Online")
    s2d = parameters.add("order_items.kenh", "S2D")
    tttm = parameters.add("order_items.kenh", "TTTM")
    hcm = parameters.add("customers.tinh_thanh_moi", "Hồ Chí Minh")
    hanoi = parameters.add("customers.tinh_thanh_moi", "Hà Nội")
    dong_nai = parameters.add("customers.tinh_thanh_moi", "Đồng Nai")
    excluded_customer = parameters.add("customers.khong_phan_tich", True)

    sql = f"""WITH months AS (
  SELECT period_month
  FROM UNNEST(GENERATE_DATE_ARRAY(
    DATE_TRUNC(DATE(@{start}, '{timezone}'), MONTH),
    DATE_SUB(DATE(@{end}, '{timezone}'), INTERVAL 1 MONTH),
    INTERVAL 1 MONTH
  )) AS period_month
),
valid_orders AS (
  SELECT
    oi.id AS customer_id,
    oi.ma_don,
    MIN(oi.ngay_gio_don) AS order_ts,
    ARRAY_AGG(oi.order_source IGNORE NULLS ORDER BY oi.ngay_gio_don, oi.line_id LIMIT 1)[SAFE_OFFSET(0)] AS order_source,
    ARRAY_AGG(oi.kenh IGNORE NULLS ORDER BY oi.ngay_gio_don, oi.line_id LIMIT 1)[SAFE_OFFSET(0)] AS kenh
  FROM {dataset}.order_items AS oi
  WHERE oi.loai_don = @{sale}
    AND COALESCE(oi.is_ban_si, FALSE) != @{wholesale}
  GROUP BY oi.id, oi.ma_don
),
first_orders AS (
  SELECT customer_id, order_ts AS first_order_ts, order_source AS first_order_source, kenh AS first_kenh
  FROM valid_orders
  QUALIFY ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY order_ts, ma_don) = 1
),
cohort AS (
  SELECT DISTINCT
    m.period_month,
    vo.customer_id
  FROM months AS m
  JOIN valid_orders AS vo
    ON DATE(vo.order_ts, '{timezone}') >= m.period_month
   AND DATE(vo.order_ts, '{timezone}') < DATE_ADD(m.period_month, INTERVAL 1 MONTH)
   AND vo.order_source = @{sale_source}
   AND vo.kenh = @{ecommerce}
),
latest_orders AS (
  SELECT
    cohort.period_month,
    cohort.customer_id,
    vo.order_source,
    vo.kenh
  FROM cohort
  JOIN valid_orders AS vo
    ON vo.customer_id = cohort.customer_id
   AND DATE(vo.order_ts, '{timezone}') < DATE_ADD(cohort.period_month, INTERVAL 1 MONTH)
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY cohort.period_month, cohort.customer_id
    ORDER BY vo.order_ts DESC, vo.ma_don DESC
  ) = 1
),
prior_other_source AS (
  SELECT
    cohort.period_month,
    cohort.customer_id,
    COUNTIF(NOT (vo.order_source = @{sale_source} AND vo.kenh = @{ecommerce})) > 0 AS bought_other_source
  FROM cohort
  LEFT JOIN valid_orders AS vo
    ON vo.customer_id = cohort.customer_id
   AND DATE(vo.order_ts, '{timezone}') < cohort.period_month
  GROUP BY cohort.period_month, cohort.customer_id
),
customer_month AS (
  SELECT
    cohort.period_month,
    cohort.customer_id,
    NULLIF(TRIM(CAST(c.phone AS STRING)), '') IS NOT NULL AS has_phone,
    c.tinh_thanh_moi,
    first_orders.first_order_ts >= TIMESTAMP(cohort.period_month, '{timezone}')
      AND first_orders.first_order_ts < TIMESTAMP(DATE_ADD(cohort.period_month, INTERVAL 1 MONTH), '{timezone}')
      AND first_orders.first_order_source = @{sale_source}
      AND first_orders.first_kenh = @{ecommerce} AS is_new,
    CASE
      WHEN latest_orders.order_source = @{pos_source} AND latest_orders.kenh = @{offline} THEN 'Offline'
      WHEN latest_orders.order_source = @{sale_source} AND latest_orders.kenh = @{online} THEN 'Online'
      WHEN latest_orders.order_source = @{sale_source} AND latest_orders.kenh = @{ecommerce} THEN 'E-commerce'
      WHEN latest_orders.order_source = @{pos_source} AND latest_orders.kenh = @{s2d} THEN 'S2D'
      WHEN latest_orders.kenh = @{tttm} THEN 'TTTM'
      ELSE 'Other'
    END AS latest_source_group,
    COALESCE(prior_other_source.bought_other_source, FALSE) AS bought_other_source
  FROM cohort
  JOIN {dataset}.customers AS c ON c.id = cohort.customer_id
  JOIN first_orders ON first_orders.customer_id = cohort.customer_id
  JOIN latest_orders
    ON latest_orders.period_month = cohort.period_month
   AND latest_orders.customer_id = cohort.customer_id
  LEFT JOIN prior_other_source
    ON prior_other_source.period_month = cohort.period_month
   AND prior_other_source.customer_id = cohort.customer_id
  WHERE COALESCE(c.khong_phan_tich, FALSE) != @{excluded_customer}
),
monthly AS (
  SELECT
    period_month,
    COUNT(*) AS total_customers,
    COUNTIF(has_phone) AS customers_with_phone,
    COUNTIF(NOT has_phone) AS customers_without_phone,
    COUNTIF(is_new) AS new_customers,
    COUNTIF(NOT is_new) AS returning_customers,
    COUNTIF(NOT is_new AND has_phone) AS returning_with_phone,
    COUNTIF(NOT is_new AND has_phone AND latest_source_group = 'Offline') AS returning_with_phone_latest_offline,
    COUNTIF(NOT is_new AND has_phone AND latest_source_group = 'Online') AS returning_with_phone_latest_online,
    COUNTIF(NOT is_new AND has_phone AND latest_source_group = 'E-commerce') AS returning_with_phone_latest_ecommerce,
    COUNTIF(NOT is_new AND has_phone AND latest_source_group = 'S2D') AS returning_with_phone_latest_s2d,
    COUNTIF(NOT is_new AND has_phone AND latest_source_group = 'TTTM') AS returning_with_phone_latest_tttm,
    COUNTIF(is_new AND has_phone) AS new_with_phone,
    COUNTIF(NOT is_new AND NOT has_phone) AS returning_without_phone,
    COUNTIF(is_new AND NOT has_phone) AS new_without_phone,
    COUNTIF(bought_other_source) AS bought_other_source_before_month,
    COUNTIF(tinh_thanh_moi = @{hcm}) AS customers_hcm,
    COUNTIF(tinh_thanh_moi = @{hanoi}) AS customers_hanoi,
    COUNTIF(tinh_thanh_moi = @{dong_nai}) AS customers_dong_nai
  FROM customer_month
  GROUP BY period_month
)
SELECT
  months.period_month,
  COALESCE(monthly.total_customers, 0) AS total_customers,
  COALESCE(monthly.customers_with_phone, 0) AS customers_with_phone,
  COALESCE(monthly.customers_without_phone, 0) AS customers_without_phone,
  COALESCE(monthly.new_customers, 0) AS new_customers,
  COALESCE(monthly.returning_customers, 0) AS returning_customers,
  COALESCE(monthly.returning_with_phone, 0) AS returning_with_phone,
  COALESCE(monthly.returning_with_phone_latest_offline, 0) AS returning_with_phone_latest_offline,
  COALESCE(monthly.returning_with_phone_latest_online, 0) AS returning_with_phone_latest_online,
  COALESCE(monthly.returning_with_phone_latest_ecommerce, 0) AS returning_with_phone_latest_ecommerce,
  COALESCE(monthly.returning_with_phone_latest_s2d, 0) AS returning_with_phone_latest_s2d,
  COALESCE(monthly.returning_with_phone_latest_tttm, 0) AS returning_with_phone_latest_tttm,
  COALESCE(monthly.new_with_phone, 0) AS new_with_phone,
  COALESCE(monthly.returning_without_phone, 0) AS returning_without_phone,
  COALESCE(monthly.new_without_phone, 0) AS new_without_phone,
  COALESCE(monthly.bought_other_source_before_month, 0) AS bought_other_source_before_month,
  COALESCE(monthly.customers_hcm, 0) AS customers_hcm,
  COALESCE(monthly.customers_hanoi, 0) AS customers_hanoi,
  COALESCE(monthly.customers_dong_nai, 0) AS customers_dong_nai
FROM months
LEFT JOIN monthly USING (period_month)
ORDER BY period_month ASC"""
    return SQLPlan(
        status="sql",
        sql=sql,
        parameters=parameters.parameters,
        clarification="",
        explanation=(
            "Deterministic monthly ecommerce customer cohort at one row per "
            "customer/month, including phone, new/returning, latest source, "
            "prior other-source history and province counts."
        ),
    )


def compile_rfm_scored_report(plan, metadata, dataset):
    """Compile a deterministic quintile RFM report for a filtered cohort."""

    validate_analysis_plan(plan, metadata)
    matching = [
        metric
        for metric in plan.metrics
        if metadata["metrics"][metric.name]
        .get("compiler", {})
        .get("type")
        == "rfm_scored_report"
    ]
    if len(plan.metrics) != 1 or len(matching) != 1:
        return None
    if (
        plan.status != "analysis"
        or plan.entity != "customer"
        or not plan.time_range
        or plan.time_range.field != "order_items.ngay_gio_don"
        or plan.dimensions
        or plan.calculations
        or plan.event_conditions
        or plan.event_any_groups
        or plan.scopes
        or plan.comparison
    ):
        return None

    customer_filters = [
        condition
        for condition in plan.filters
        if condition.field.startswith("customers.")
    ]
    fact_filters = [
        condition
        for condition in plan.filters
        if condition.field.startswith("order_items.")
    ]
    if len(customer_filters) + len(fact_filters) != len(plan.filters):
        return None

    parameters = _ParameterBuilder(metadata)
    customer_filters = _merge_filters(
        customer_filters,
        default_business_filters(plan, "customers", metadata),
    )
    fact_filters = _merge_filters(
        fact_filters,
        default_business_filters(plan, "order_items", metadata),
    )
    customer_where = _filters_sql(
        customer_filters,
        table_alias="c",
        parameters=parameters,
        metadata=metadata,
    )
    fact_where = _filters_sql(
        fact_filters,
        table_alias="oi",
        parameters=parameters,
        metadata=metadata,
    )
    start = parameters.add(
        "order_items.ngay_gio_don", plan.time_range.start
    )
    end = parameters.add(
        "order_items.ngay_gio_don", plan.time_range.end
    )
    sale = parameters.add("order_items.loai_don", "Bán")
    timezone = metadata["business"]["timezone"]
    requested_limit = plan.limit or 5
    top_limit = min(requested_limit, 100)

    sql = f"""WITH base_customers AS (
  SELECT c.id AS customer_id
  FROM {dataset}.customers AS c
  WHERE {customer_where}
),
eligible_sales AS (
  SELECT
    oi.id AS customer_id,
    oi.ma_don,
    oi.ngay_gio_don,
    oi.thanh_tien
  FROM {dataset}.order_items AS oi
  JOIN base_customers AS bc ON bc.customer_id = oi.id
  WHERE oi.loai_don = @{sale}
    AND oi.ngay_gio_don >= @{start}
    AND oi.ngay_gio_don < @{end}
    AND ({fact_where})
),
raw_rfm AS (
  SELECT
    customer_id,
    DATE_DIFF(
      DATE_SUB(DATE(@{end}, '{timezone}'), INTERVAL 1 DAY),
      DATE(MAX(ngay_gio_don), '{timezone}'),
      DAY
    ) AS recency_days,
    COUNT(DISTINCT ma_don) AS frequency,
    SUM(COALESCE(thanh_tien, 0)) AS monetary
  FROM eligible_sales
  GROUP BY customer_id
),
scored_rfm AS (
  SELECT
    customer_id,
    recency_days,
    frequency,
    monetary,
    CAST(CEIL(5 * CUME_DIST() OVER (ORDER BY recency_days DESC)) AS INT64) AS r_score,
    CAST(CEIL(5 * CUME_DIST() OVER (ORDER BY frequency ASC)) AS INT64) AS f_score,
    CAST(CEIL(5 * CUME_DIST() OVER (ORDER BY monetary ASC)) AS INT64) AS m_score
  FROM raw_rfm
),
summary AS (
  SELECT
    COUNT(*) AS total_customers,
    COUNTIF(r_score = 5 AND f_score = 5 AND m_score = 5) AS rfm_555_customers,
    AVG(recency_days) AS avg_recency_days,
    AVG(frequency) AS avg_frequency,
    AVG(monetary) AS avg_monetary
  FROM scored_rfm
),
top_customers AS (
  SELECT *
  FROM scored_rfm
  ORDER BY monetary DESC, frequency DESC, recency_days ASC, customer_id
  LIMIT {top_limit}
)
SELECT
  top_customers.customer_id,
  top_customers.recency_days,
  top_customers.frequency,
  top_customers.monetary,
  top_customers.r_score,
  top_customers.f_score,
  top_customers.m_score,
  summary.total_customers,
  summary.rfm_555_customers,
  summary.avg_recency_days,
  summary.avg_frequency,
  summary.avg_monetary
FROM top_customers
CROSS JOIN summary
ORDER BY monetary DESC, frequency DESC, recency_days ASC, customer_id"""
    return SQLPlan(
        status="sql",
        sql=sql,
        parameters=parameters.parameters,
        clarification="",
        explanation=(
            "Deterministic RFM quintile report: R uses lower recency as better; "
            "F and M use higher values as better; summary is repeated beside "
            "the requested top Monetary customers."
        ),
    )


def compile_plan(plan, metadata, dataset):
    # Dataset name is configuration, never user-supplied SQL.
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',dataset): raise ValueError('Invalid dataset identifier')
    if plan.status == 'analysis' and has_scope_specific_defaults(plan, metadata):
        if can_compile_customer_plan(plan, metadata):
            return compile_customer_plan(plan, metadata, dataset)
        return None  # shared fact WHERE cannot represent different scope defaults safely
    return (
        compile_rfm_scored_report(plan, metadata, dataset)
        or compile_monthly_ecommerce_customer_report(plan, metadata, dataset)
        or compile_first_event_count_plan(plan, metadata, dataset)
        or compile_customer_plan(plan,metadata,dataset)
        or compile_aggregate_plan(plan,metadata,dataset)
    )
