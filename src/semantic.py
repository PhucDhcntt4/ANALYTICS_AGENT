"""Đọc và kiểm tra Semantic Catalog trước khi giao metadata cho AI."""

from __future__ import annotations

import copy
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .analysis_plan import FilterCondition

from .config import load_settings


NAME_PATTERN = re.compile(r"^[a-z_][a-z0-9_]*$")
ALLOWED_CARDINALITIES = {"one-to-one", "one-to-many", "many-to-one", "many-to-many"}
ALLOWED_ENTITY_TYPES = {"sales", "order", "customer", "product", "generic"}
ALLOWED_DIMENSION_TYPES = {"categorical", "time", "boolean", "identifier"}
ALLOWED_TIME_GRAINS = {"day", "week", "month", "quarter", "year"}
ALLOWED_FILTER_RULE_TYPES = {"exclusion_flag", "classification_flag"}
ALLOWED_CONCEPT_TYPES = {
    "filter",
    "first_event",
    "field_presence",
    "event_exclusion",
}


class CatalogError(ValueError):
    """Semantic Catalog không đúng cấu trúc hoặc tham chiếu không hợp lệ."""


def _mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CatalogError(f"{path} phải là object")
    return value


def _non_empty_text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CatalogError(f"{path} phải là chuỗi không rỗng")
    return value


def _aliases(value: Any, path: str) -> list[str]:
    """Validate optional natural-language aliases used by the planner."""

    if value is None:
        return []
    if not isinstance(value, list) or any(
        not isinstance(alias, str) or not alias.strip()
        for alias in value
    ):
        raise CatalogError(f"{path} phải là danh sách chuỗi không rỗng")
    normalized = [alias.strip().casefold() for alias in value]
    if len(normalized) != len(set(normalized)):
        raise CatalogError(f"{path} không được chứa alias trùng nhau")
    return [alias.strip() for alias in value]


def _split_column_reference(reference: Any, path: str) -> tuple[str, str]:
    text = _non_empty_text(reference, path)
    parts = text.split(".")
    if len(parts) != 2 or not all(NAME_PATTERN.fullmatch(part) for part in parts):
        raise CatalogError(f"{path} phải có dạng table.column")
    return parts[0], parts[1]


def _existing_column(
    reference: Any,
    path: str,
    tables: dict[str, Any],
) -> tuple[str, str, dict[str, Any]]:
    table_name, column_name = _split_column_reference(reference, path)
    if (
        table_name not in tables
        or column_name not in tables[table_name]["columns"]
    ):
        raise CatalogError(f"{path} tham chiếu column không tồn tại")
    return table_name, column_name, tables[table_name]["columns"][column_name]


def validate_catalog(data: Any) -> dict[str, Any]:
    root = _mapping(data, "catalog")
    if root.get("version") != 1:
        raise CatalogError("catalog.version hiện chỉ hỗ trợ giá trị 1")
    if root.get("schema") != "analytics":
        raise CatalogError("catalog.schema phải là analytics")

    business = _mapping(root.get("business"), "business")
    _non_empty_text(business.get("currency"), "business.currency")
    _non_empty_text(business.get("timezone"), "business.timezone")
    if not isinstance(business.get("kpis_verified"), bool):
        raise CatalogError("business.kpis_verified phải là true hoặc false")
    valid_states = business.get("valid_order_states", [])
    if not isinstance(valid_states, list):
        raise CatalogError("business.valid_order_states phải là danh sách")
    if any(not isinstance(state, str) or not state for state in valid_states):
        raise CatalogError("Mỗi valid_order_states phải là chuỗi không rỗng")
    if len(set(valid_states)) != len(valid_states):
        raise CatalogError("business.valid_order_states không được trùng nhau")

    all_states = business.get("all_order_states", valid_states)
    if not isinstance(all_states, list):
        raise CatalogError("business.all_order_states phải là danh sách")
    if any(not isinstance(state, str) or not state for state in all_states):
        raise CatalogError("Mỗi all_order_states phải là chuỗi không rỗng")
    if len(set(all_states)) != len(all_states):
        raise CatalogError("business.all_order_states không được trùng nhau")
    if not set(valid_states).issubset(all_states):
        raise CatalogError(
            "business.valid_order_states phải thuộc business.all_order_states"
        )

    cancelled_states = business.get("cancelled_order_states", [])
    if not isinstance(cancelled_states, list):
        raise CatalogError("business.cancelled_order_states phải là danh sách")
    if any(not isinstance(state, str) or not state for state in cancelled_states):
        raise CatalogError("Mỗi cancelled_order_states phải là chuỗi không rỗng")
    if len(set(cancelled_states)) != len(cancelled_states):
        raise CatalogError("business.cancelled_order_states không được trùng nhau")
    if not set(cancelled_states).issubset(all_states):
        raise CatalogError(
            "business.cancelled_order_states phải thuộc business.all_order_states"
        )
    paid_only_source = business.get("paid_only_source", False)
    if not isinstance(paid_only_source, bool):
        raise CatalogError("business.paid_only_source phải là true hoặc false")
    if business["kpis_verified"] and not valid_states and not paid_only_source:
        raise CatalogError(
            "KPI verified cần valid_order_states hoặc paid_only_source=true"
        )

    query_policy = business.get("query_policy", {})
    if not isinstance(query_policy, dict):
        raise CatalogError("business.query_policy phải là object")
    for policy_name in (
        "allow_cte",
        "allow_subquery",
        "allow_window_functions",
        "allow_set_operations",
        "allow_persistent_objects",
        "allow_external_sources",
    ):
        if policy_name in query_policy and not isinstance(
            query_policy[policy_name],
            bool,
        ):
            raise CatalogError(
                f"business.query_policy.{policy_name} phải là boolean"
            )
    complex_strategy = query_policy.get("complex_query_strategy", [])
    if not isinstance(complex_strategy, list) or any(
        not isinstance(step, str) or not step.strip()
        for step in complex_strategy
    ):
        raise CatalogError(
            "business.query_policy.complex_query_strategy phải là danh sách chuỗi"
        )

    tables = _mapping(root.get("tables"), "tables")
    if not tables:
        raise CatalogError("tables không được rỗng")
    for table_name, raw_spec in tables.items():
        if not isinstance(table_name, str) or not NAME_PATTERN.fullmatch(table_name):
            raise CatalogError(f"Tên table không hợp lệ: {table_name!r}")
        spec = _mapping(raw_spec, f"tables.{table_name}")
        _non_empty_text(spec.get("description"), f"tables.{table_name}.description")
        _aliases(spec.get("aliases"), f"tables.{table_name}.aliases")
        columns = _mapping(spec.get("columns"), f"tables.{table_name}.columns")
        if not columns:
            raise CatalogError(f"tables.{table_name}.columns không được rỗng")
        for column_name, raw_column in columns.items():
            if not isinstance(column_name, str) or not NAME_PATTERN.fullmatch(column_name):
                raise CatalogError(f"Tên column không hợp lệ: {table_name}.{column_name}")
            column = _mapping(raw_column, f"tables.{table_name}.columns.{column_name}")
            _non_empty_text(column.get("description"), f"tables.{table_name}.columns.{column_name}.description")
            _non_empty_text(column.get("data_type"), f"tables.{table_name}.columns.{column_name}.data_type")
            _aliases(
                column.get("aliases"),
                f"tables.{table_name}.columns.{column_name}.aliases",
            )
        primary_key = spec.get("primary_key")
        keys = primary_key if isinstance(primary_key,list) else [primary_key]
        if not keys or any(not isinstance(k,str) or k not in columns for k in keys) or len(set(keys)) != len(keys):
            raise CatalogError(f"Invalid primary key for {table_name}")
        distinct_allowed = spec.get("distinct_allowed", [])
        if not isinstance(distinct_allowed, list) or any(column not in columns for column in distinct_allowed):
            raise CatalogError(f"tables.{table_name}.distinct_allowed chứa column không hợp lệ")

    entities = _mapping(root.get("entities", {}), "entities")
    for entity_name, raw_entity in entities.items():
        if not isinstance(entity_name, str) or not NAME_PATTERN.fullmatch(entity_name):
            raise CatalogError(f"Tên entity không hợp lệ: {entity_name!r}")
        entity = _mapping(raw_entity, f"entities.{entity_name}")
        _non_empty_text(entity.get("description"), f"entities.{entity_name}.description")
        _aliases(entity.get("aliases"), f"entities.{entity_name}.aliases")
        entity_type = entity.get("type", "generic")
        if entity_type not in ALLOWED_ENTITY_TYPES:
            raise CatalogError(f"entities.{entity_name}.type không hợp lệ")
        base_table = _non_empty_text(
            entity.get("base_table"),
            f"entities.{entity_name}.base_table",
        )
        if base_table not in tables:
            raise CatalogError(f"entities.{entity_name}.base_table không tồn tại")
        grain = entity.get("grain")
        if not isinstance(grain, list) or not grain:
            raise CatalogError(f"entities.{entity_name}.grain phải là danh sách không rỗng")
        for index, reference in enumerate(grain):
            _existing_column(
                reference,
                f"entities.{entity_name}.grain[{index}]",
                tables,
            )
        if "default_time_field" in entity:
            _, _, column = _existing_column(
                entity["default_time_field"],
                f"entities.{entity_name}.default_time_field",
                tables,
            )
            if column.get("semantic_type") != "time":
                raise CatalogError(
                    f"entities.{entity_name}.default_time_field phải là cột time"
                )

    dimensions = _mapping(root.get("dimensions", {}), "dimensions")
    for dimension_name, raw_dimension in dimensions.items():
        if not isinstance(dimension_name, str) or not NAME_PATTERN.fullmatch(dimension_name):
            raise CatalogError(f"Tên dimension không hợp lệ: {dimension_name!r}")
        dimension = _mapping(raw_dimension, f"dimensions.{dimension_name}")
        _non_empty_text(
            dimension.get("description"),
            f"dimensions.{dimension_name}.description",
        )
        _aliases(
            dimension.get("aliases"),
            f"dimensions.{dimension_name}.aliases",
        )
        _, _, column = _existing_column(
            dimension.get("field"),
            f"dimensions.{dimension_name}.field",
            tables,
        )
        dimension_type = dimension.get("type")
        if dimension_type not in ALLOWED_DIMENSION_TYPES:
            raise CatalogError(f"dimensions.{dimension_name}.type không hợp lệ")
        grains = dimension.get("supported_grains", [])
        if not isinstance(grains, list) or any(
            grain not in ALLOWED_TIME_GRAINS for grain in grains
        ):
            raise CatalogError(
                f"dimensions.{dimension_name}.supported_grains không hợp lệ"
            )
        if grains and dimension_type != "time":
            raise CatalogError(
                f"dimensions.{dimension_name} chỉ cột time mới có supported_grains"
            )
        if dimension_type == "time" and column.get("semantic_type") != "time":
            raise CatalogError(f"dimensions.{dimension_name}.field phải là cột time")

    filter_rules = _mapping(root.get("filter_rules", {}), "filter_rules")
    for reference, raw_rule in filter_rules.items():
        _, _, column = _existing_column(
            reference,
            f"filter_rules.{reference}",
            tables,
        )
        rule = _mapping(raw_rule, f"filter_rules.{reference}")
        _non_empty_text(rule.get("description"), f"filter_rules.{reference}.description")
        rule_type = rule.get("type")
        if rule_type not in ALLOWED_FILTER_RULE_TYPES:
            raise CatalogError(f"filter_rules.{reference}.type không hợp lệ")
        if str(column.get("data_type", "")).upper() not in {"BOOL", "BOOLEAN"}:
            raise CatalogError(f"filter_rules.{reference} phải tham chiếu cột BOOL")
        if not isinstance(rule.get("apply_only_when_requested"), bool):
            raise CatalogError(
                f"filter_rules.{reference}.apply_only_when_requested phải là boolean"
            )
        if rule_type == "exclusion_flag":
            _non_empty_text(rule.get("true_meaning"), f"filter_rules.{reference}.true_meaning")
            _non_empty_text(rule.get("false_meaning"), f"filter_rules.{reference}.false_meaning")
            if not isinstance(rule.get("null_as"), bool):
                raise CatalogError(f"filter_rules.{reference}.null_as phải là boolean")

    business_concepts = _mapping(
        root.get("business_concepts", {}),
        "business_concepts",
    )
    for concept_name, raw_concept in business_concepts.items():
        if not isinstance(concept_name, str) or not NAME_PATTERN.fullmatch(concept_name):
            raise CatalogError(f"Tên business concept không hợp lệ: {concept_name!r}")
        concept = _mapping(raw_concept, f"business_concepts.{concept_name}")
        _non_empty_text(
            concept.get("description"),
            f"business_concepts.{concept_name}.description",
        )
        entity_name = _non_empty_text(
            concept.get("entity"),
            f"business_concepts.{concept_name}.entity",
        )
        if entity_name not in entities:
            raise CatalogError(f"business_concepts.{concept_name}.entity không tồn tại")
        concept_type = concept.get("type")
        if concept_type not in ALLOWED_CONCEPT_TYPES:
            raise CatalogError(f"business_concepts.{concept_name}.type không hợp lệ")
        aliases = concept.get("aliases", [])
        if not isinstance(aliases, list) or any(
            not isinstance(alias, str) or not alias.strip()
            for alias in aliases
        ):
            raise CatalogError(
                f"business_concepts.{concept_name}.aliases phải là danh sách chuỗi"
            )
        if "source_entity" in concept and concept["source_entity"] not in entities:
            raise CatalogError(
                f"business_concepts.{concept_name}.source_entity không tồn tại"
            )
        for key in ("customer_key", "event_key", "event_time", "field"):
            if key not in concept:
                continue
            _, _, column = _existing_column(
                concept[key],
                f"business_concepts.{concept_name}.{key}",
                tables,
            )
            if key == "event_time" and column.get("semantic_type") != "time":
                raise CatalogError(
                    f"business_concepts.{concept_name}.event_time phải là cột time"
                )
        auto_event_fields = concept.get("auto_apply_to_event_fields", [])
        if not isinstance(auto_event_fields, list):
            raise CatalogError(
                f"business_concepts.{concept_name}.auto_apply_to_event_fields "
                "phải là danh sách"
            )
        for index, reference in enumerate(auto_event_fields):
            _existing_column(
                reference,
                f"business_concepts.{concept_name}."
                f"auto_apply_to_event_fields[{index}]",
                tables,
            )
        required_filters = concept.get("required_filters", [])
        if not isinstance(required_filters, list):
            raise CatalogError(
                f"business_concepts.{concept_name}.required_filters phải là danh sách"
            )
        for index, raw_filter in enumerate(required_filters):
            path = f"business_concepts.{concept_name}.required_filters[{index}]"
            try:
                condition = FilterCondition.model_validate(raw_filter)
            except ValidationError as exc:
                raise CatalogError(f"{path} không hợp lệ: {exc}") from exc
            _existing_column(condition.field, f"{path}.field", tables)

    dimension_aliases = business.get("dimension_aliases", {})
    if not isinstance(dimension_aliases, dict):
        raise CatalogError("business.dimension_aliases phải là object")
    for reference, raw_aliases in dimension_aliases.items():
        table_name, column_name = _split_column_reference(
            reference,
            f"business.dimension_aliases.{reference}",
        )
        if table_name not in tables or column_name not in tables[table_name]["columns"]:
            raise CatalogError(
                f"business.dimension_aliases.{reference} tham chiếu column không tồn tại"
            )
        if column_name not in tables[table_name].get("distinct_allowed", []):
            raise CatalogError(
                f"business.dimension_aliases.{reference} phải thuộc distinct_allowed"
            )
        aliases = _mapping(
            raw_aliases,
            f"business.dimension_aliases.{reference}",
        )
        for alias, canonical in aliases.items():
            _non_empty_text(
                alias,
                f"business.dimension_aliases.{reference}.alias",
            )
            _non_empty_text(
                canonical,
                f"business.dimension_aliases.{reference}.{alias}",
            )

    relationships = root.get("relationships")
    if not isinstance(relationships, list):
        raise CatalogError("relationships phải là danh sách")
    for index, raw_relation in enumerate(relationships):
        relation = _mapping(raw_relation, f"relationships[{index}]")
        for side in ("from", "to"):
            table_name, column_name = _split_column_reference(relation.get(side), f"relationships[{index}].{side}")
            if table_name not in tables or column_name not in tables[table_name]["columns"]:
                raise CatalogError(f"relationships[{index}].{side} tham chiếu column không tồn tại")
        if relation.get("cardinality") not in ALLOWED_CARDINALITIES:
            raise CatalogError(f"relationships[{index}].cardinality không hợp lệ")

    metrics = _mapping(root.get("metrics"), "metrics")
    if not metrics:
        raise CatalogError("metrics không được rỗng")
    for metric_name, raw_metric in metrics.items():
        if not isinstance(metric_name, str) or not NAME_PATTERN.fullmatch(metric_name):
            raise CatalogError(f"Tên metric không hợp lệ: {metric_name!r}")
        metric = _mapping(raw_metric, f"metrics.{metric_name}")
        _non_empty_text(metric.get("description"), f"metrics.{metric_name}.description")
        _aliases(metric.get("aliases"), f"metrics.{metric_name}.aliases")
        source = _non_empty_text(metric.get("source"), f"metrics.{metric_name}.source")
        if source not in tables:
            raise CatalogError(f"metrics.{metric_name}.source không tồn tại")
        if not metric.get("expression") and not metric.get("formula"):
            raise CatalogError(f"metrics.{metric_name} phải có expression hoặc formula")
        if "time_column" in metric:
            time_table, time_column = _split_column_reference(metric["time_column"], f"metrics.{metric_name}.time_column")
            if time_table not in tables or time_column not in tables[time_table]["columns"]:
                raise CatalogError(f"metrics.{metric_name}.time_column không tồn tại")
    return root


@lru_cache(maxsize=8)
def _load_catalog_cached(path_text: str) -> dict[str, Any]:
    path = Path(path_text)
    if not path.is_file():
        raise CatalogError(f"Không tìm thấy Semantic Catalog: {path}")
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CatalogError(f"YAML không hợp lệ: {path}") from exc
    return validate_catalog(content)


def load_catalog(path: Path) -> dict[str, Any]:
    """Đọc một catalog cụ thể và trả bản sao để caller không sửa cache."""
    return copy.deepcopy(_load_catalog_cached(str(path.resolve())))


def catalog() -> dict[str, Any]:
    """Đọc catalog được chọn trong cấu hình .env."""
    return load_catalog(load_settings().semantic_path)


def table_spec(table_name: str) -> dict[str, Any]:
    tables = catalog()["tables"]
    if table_name not in tables:
        raise CatalogError(f"Table {table_name!r} không được phép")
    return tables[table_name]


def metric_spec(metric_name: str) -> dict[str, Any]:
    metrics = catalog()["metrics"]
    if metric_name not in metrics:
        raise CatalogError(f"Metric {metric_name!r} chưa được định nghĩa")
    return metrics[metric_name]

