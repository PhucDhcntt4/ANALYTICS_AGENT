"""Validate an AnalysisPlan against the active Semantic Catalog."""

from __future__ import annotations

from collections import defaultdict, deque
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable

from .analysis_plan import AnalysisPlan, FilterCondition
from .semantic import catalog
from .semantic_resolver import validate_scope_contract, scoped_filters, time_filters


class AnalysisValidationError(ValueError):
    """The semantic analysis request cannot be executed safely."""


_STRING_TYPES = {"STRING", "TEXT", "VARCHAR"}
_INTEGER_TYPES = {"INTEGER", "INT64", "BIGINT", "INT"}
_NUMERIC_TYPES = {"NUMERIC", "DECIMAL", "BIGNUMERIC", "FLOAT", "FLOAT64"}
_TIME_TYPES = {"DATE", "DATETIME", "TIMESTAMP", "TIMESTAMPTZ"}
_BOOLEAN_TYPES = {"BOOL", "BOOLEAN"}

_OPERATORS_BY_KIND = {
    "string": {"eq", "ne", "in", "not_in", "contains", "is_null", "is_not_null"},
    "numeric": {"eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "between", "is_null", "is_not_null"},
    "time": {"eq", "ne", "gt", "gte", "lt", "lte", "between", "is_null", "is_not_null"},
    "boolean": {"eq", "ne", "in", "not_in", "is_null", "is_not_null"},
}


def _column(
    semantic_catalog: dict[str, Any],
    reference: str,
) -> tuple[str, str, dict[str, Any]]:
    parts = reference.split(".")
    if len(parts) != 2:
        raise AnalysisValidationError(
            f"Field {reference!r} phải có dạng table.column"
        )
    table_name, column_name = parts
    tables = semantic_catalog["tables"]
    if table_name not in tables:
        raise AnalysisValidationError(f"Table {table_name!r} không tồn tại")
    columns = tables[table_name]["columns"]
    if column_name not in columns:
        raise AnalysisValidationError(f"Field {reference!r} không tồn tại")
    return table_name, column_name, columns[column_name]


def _data_kind(data_type: str) -> str:
    normalized = data_type.strip().upper()
    if normalized in _STRING_TYPES:
        return "string"
    if normalized in _INTEGER_TYPES | _NUMERIC_TYPES:
        return "numeric"
    if normalized in _TIME_TYPES:
        return "time"
    if normalized in _BOOLEAN_TYPES:
        return "boolean"
    raise AnalysisValidationError(f"Data type {data_type!r} chưa được hỗ trợ")


def resolve_dimension_spec(
    semantic_catalog: dict[str, Any],
    reference: str,
) -> tuple[str, dict[str, Any]]:
    """Resolve an output/grouping field directly from the catalog schema.

    Explicit entries under ``dimensions`` remain useful for business aliases and
    custom time-grain metadata, but they are not an allowlist. Any physical
    column declared under ``tables.<table>.columns`` can be selected, grouped,
    sorted, or filtered by an AnalysisPlan.
    """

    explicit_dimensions = {
        spec["field"]: (name, spec)
        for name, spec in semantic_catalog.get("dimensions", {}).items()
    }
    if reference in explicit_dimensions:
        return explicit_dimensions[reference]

    table_name, column_name, column = _column(semantic_catalog, reference)
    kind = _data_kind(str(column["data_type"]))
    inferred: dict[str, Any] = {
        "field": reference,
        "description": column.get(
            "description",
            f"Field {column_name} from {table_name}",
        ),
        "type": "time" if kind == "time" else "categorical",
        "inferred_from_schema": True,
    }
    if kind == "time":
        inferred["supported_grains"] = [
            "day",
            "week",
            "month",
            "quarter",
            "year",
        ]
    return f"{table_name}_{column_name}", inferred


def _iter_filter_values(condition: FilterCondition) -> Iterable[Any]:
    if condition.operator in {"in", "not_in", "between"}:
        return condition.value
    if condition.operator in {"is_null", "is_not_null"}:
        return ()
    return (condition.value,)


def _validate_value_type(
    condition: FilterCondition,
    kind: str,
) -> None:
    for value in _iter_filter_values(condition):
        if kind == "string" and not isinstance(value, str):
            raise AnalysisValidationError(
                f"Filter {condition.field} cần giá trị STRING"
            )
        if kind == "numeric" and (
            isinstance(value, bool)
            or not isinstance(value, (int, float, Decimal))
        ):
            raise AnalysisValidationError(
                f"Filter {condition.field} cần giá trị số"
            )
        if kind == "boolean" and not isinstance(value, bool):
            raise AnalysisValidationError(
                f"Filter {condition.field} cần giá trị boolean"
            )
        if kind == "time":
            if isinstance(value, (date, datetime)):
                continue
            if not isinstance(value, str):
                raise AnalysisValidationError(
                    f"Filter {condition.field} cần giá trị thời gian ISO 8601"
                )
            try:
                if "T" in value or " " in value:
                    datetime.fromisoformat(value.replace("Z", "+00:00"))
                else:
                    date.fromisoformat(value)
            except ValueError as exc:
                raise AnalysisValidationError(
                    f"Filter {condition.field} cần giá trị thời gian ISO 8601"
                ) from exc


def _validate_filter(
    condition: FilterCondition,
    semantic_catalog: dict[str, Any],
) -> str:
    table_name, _, column = _column(semantic_catalog, condition.field)
    kind = _data_kind(str(column["data_type"]))
    if condition.operator not in _OPERATORS_BY_KIND[kind]:
        raise AnalysisValidationError(
            f"Operator {condition.operator!r} không hợp lệ cho "
            f"{condition.field} ({kind})"
        )
    _validate_value_type(condition, kind)
    return table_name


def _relationship_graph(semantic_catalog: dict[str, Any]) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = defaultdict(set)
    for relation in semantic_catalog.get("relationships", []):
        left = relation["from"].split(".", 1)[0]
        right = relation["to"].split(".", 1)[0]
        graph[left].add(right)
        graph[right].add(left)
    return graph


def _reachable_tables(
    start: str,
    semantic_catalog: dict[str, Any],
) -> set[str]:
    graph = _relationship_graph(semantic_catalog)
    visited = {start}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        for neighbor in graph.get(current, set()):
            if neighbor in visited:
                continue
            visited.add(neighbor)
            queue.append(neighbor)
    return visited


def validate_analysis_plan(
    plan: AnalysisPlan,
    semantic_catalog: dict[str, Any] | None = None,
) -> AnalysisPlan:
    """Return the unchanged plan when all semantic references are valid."""

    if plan.status == "clarify":
        return plan

    metadata = semantic_catalog or catalog()
    entities = metadata.get("entities", {})
    metrics = metadata["metrics"]
    concepts = metadata.get("business_concepts", {})

    if plan.entity not in entities:
        raise AnalysisValidationError(f"Entity {plan.entity!r} không tồn tại")
    try:
        validate_scope_contract(plan, metadata)
    except (ValueError, KeyError) as exc:
        raise AnalysisValidationError(str(exc)) from exc
    base_table = entities[plan.entity]["base_table"]
    used_tables = {base_table}

    metric_output_names: set[str] = set()
    seen_metrics: set[str] = set()
    for request in plan.metrics:
        seen_metrics.add(request.name)
        if request.name not in metrics:
            raise AnalysisValidationError(f"Metric {request.name!r} không tồn tại")
        if (
            request.name.endswith("_pct")
            and request.alias not in {None, request.name}
        ):
            raise AnalysisValidationError(
                f"Metric phần trăm {request.name!r} phải giữ alias "
                f"{request.name!r} để client nhận diện đúng định dạng"
            )
        used_tables.add(metrics[request.name]["source"])
        alias = request.alias or request.name
        if alias.casefold() in {x.casefold() for x in metric_output_names}:
            raise AnalysisValidationError(f"Duplicate metric alias {alias}")
        metric_output_names.add(alias)
        if request.scope:
            for condition in scoped_filters(plan, request.scope, [], None, metrics[request.name]["source"], metadata):
                used_tables.add(_validate_filter(condition, metadata))

    dimension_output_names: set[str] = set()
    seen_dimension_fields: set[str] = set()
    for request in plan.dimensions:
        if request.field in seen_dimension_fields:
            raise AnalysisValidationError(f"Dimension {request.field!r} bị lặp")
        seen_dimension_fields.add(request.field)
        dimension_name, dimension = resolve_dimension_spec(
            metadata,
            request.field,
        )
        table_name, _, _ = _column(metadata, request.field)
        used_tables.add(table_name)
        if request.time_grain:
            if dimension["type"] != "time":
                raise AnalysisValidationError(
                    f"Dimension {dimension_name!r} không phải time dimension"
                )
            if request.time_grain not in dimension.get("supported_grains", []):
                raise AnalysisValidationError(
                    f"Time grain {request.time_grain!r} không được hỗ trợ "
                    f"bởi dimension {dimension_name!r}"
                )
        dimension_output_names.add(
            request.alias or request.field.rsplit(".", 1)[-1]
        )

    calculation_output_names: set[str] = set()
    for calculation in plan.calculations:
        if calculation.alias in calculation_output_names:
            raise AnalysisValidationError(
                f"Calculation alias {calculation.alias!r} bị lặp"
            )
        calculation_output_names.add(calculation.alias)
        calculation_table, _, calculation_column = _column(
            metadata,
            calculation.field,
        )
        if calculation.operation in {"sum", "avg"} and _data_kind(
            str(calculation_column["data_type"])
        ) != "numeric":
            raise AnalysisValidationError(
                f"Calculation {calculation.alias!r} cần field số cho "
                f"operation {calculation.operation!r}"
            )
        used_tables.add(calculation_table)
        for condition in scoped_filters(plan, calculation.scope, calculation.filters, calculation.event_type, calculation_table, metadata):
            filter_table = _validate_filter(condition, metadata)
            if filter_table != calculation_table:
                raise AnalysisValidationError(
                    f"Calculation {calculation.alias!r} không được lọc chéo "
                    f"từ {calculation_table!r} sang {filter_table!r}"
                )
            used_tables.add(filter_table)

    seen_event_names: set[str] = set()
    for event in plan.event_conditions:
        if event.name in seen_event_names:
            raise AnalysisValidationError(
                f"Event condition {event.name!r} bị lặp"
            )
        seen_event_names.add(event.name)
        if event.source not in metadata["tables"]:
            raise AnalysisValidationError(
                f"Event source {event.source!r} không tồn tại"
            )
        used_tables.add(event.source)
        # Reject ambiguous closed time ranges before semantic scope expansion.
        # This keeps the half-open interval contract explicit even when an
        # event is also missing its purchase/transaction classification.
        for condition in event.filters:
            _, _, event_column = _column(metadata, condition.field)
            if (
                _data_kind(str(event_column["data_type"])) == "time"
                and condition.operator == "between"
            ):
                raise AnalysisValidationError(
                    f"Event {event.name!r} không dùng BETWEEN cho thời gian; "
                    "hãy dùng gte(start) và lt(end) để tạo khoảng nửa mở"
                )
        for condition in scoped_filters(plan, event.scope, event.filters, event.event_type, event.source, metadata):
            filter_table = _validate_filter(condition, metadata)
            if filter_table != event.source:
                raise AnalysisValidationError(
                    f"Event {event.name!r} chỉ được lọc field thuộc "
                    f"source {event.source!r}"
                )
            used_tables.add(filter_table)

    for condition in plan.filters:
        used_tables.add(_validate_filter(condition, metadata))

    if plan.time_range:
        table_name, _, column = _column(metadata, plan.time_range.field)
        if _data_kind(str(column["data_type"])) != "time":
            raise AnalysisValidationError(
                f"Time range field {plan.time_range.field!r} không phải cột thời gian"
            )
        used_tables.add(table_name)

    if len(set(plan.concepts)) != len(plan.concepts):
        raise AnalysisValidationError("Business concept bị lặp")
    for concept_name in plan.concepts:
        if concept_name not in concepts:
            raise AnalysisValidationError(
                f"Business concept {concept_name!r} không tồn tại"
            )
        concept = concepts[concept_name]
        source_entity = concept.get("source_entity")
        if source_entity:
            used_tables.add(entities[source_entity]["base_table"])
        for key in ("customer_key", "event_key", "event_time", "field"):
            if key in concept:
                table_name, _, _ = _column(metadata, concept[key])
                used_tables.add(table_name)
        for raw_filter in concept.get("required_filters", []):
            used_tables.add(
                _validate_filter(
                    FilterCondition.model_validate(raw_filter),
                    metadata,
                )
            )

    reachable = _reachable_tables(base_table, metadata)
    unreachable = sorted(used_tables - reachable)
    if unreachable:
        raise AnalysisValidationError(
            f"Không có relationship từ {base_table!r} tới {unreachable}"
        )

    all_outputs = [m.alias or m.name for m in plan.metrics] + [d.alias or d.field.split(".")[-1] for d in plan.dimensions] + [c.alias for c in plan.calculations]
    if len({x.casefold() for x in all_outputs}) != len(all_outputs):
        raise AnalysisValidationError("Duplicate output aliases")
    if any(e.name.casefold() in {x.casefold() for x in all_outputs} | {"customer_id"} for e in plan.event_conditions):
        raise AnalysisValidationError("Event alias conflicts with output or internal key")
    duplicate_outputs = (
        metric_output_names & dimension_output_names
        | metric_output_names & calculation_output_names
        | dimension_output_names & calculation_output_names
    )
    if duplicate_outputs:
        raise AnalysisValidationError(
            f"Output alias bị trùng: {sorted(duplicate_outputs)}"
        )

    allowed_sort_fields = (
        metric_output_names
        | dimension_output_names
        | calculation_output_names
    )
    for sort in plan.sort:
        if sort.field not in allowed_sort_fields:
            raise AnalysisValidationError(
                f"Sort field {sort.field!r} không có trong output của plan"
            )

    if plan.comparison and plan.comparison.metric not in seen_metrics:
        raise AnalysisValidationError(
            f"Comparison metric {plan.comparison.metric!r} không có trong metrics"
        )

    return plan
