"""Đọc và kiểm tra Semantic Catalog trước khi giao metadata cho AI."""

from __future__ import annotations

import copy
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .config import load_settings


NAME_PATTERN = re.compile(r"^[a-z_][a-z0-9_]*$")
ALLOWED_CARDINALITIES = {"one-to-one", "one-to-many", "many-to-one", "many-to-many"}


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


def _split_column_reference(reference: Any, path: str) -> tuple[str, str]:
    text = _non_empty_text(reference, path)
    parts = text.split(".")
    if len(parts) != 2 or not all(NAME_PATTERN.fullmatch(part) for part in parts):
        raise CatalogError(f"{path} phải có dạng table.column")
    return parts[0], parts[1]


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

    tables = _mapping(root.get("tables"), "tables")
    if not tables:
        raise CatalogError("tables không được rỗng")
    for table_name, raw_spec in tables.items():
        if not isinstance(table_name, str) or not NAME_PATTERN.fullmatch(table_name):
            raise CatalogError(f"Tên table không hợp lệ: {table_name!r}")
        spec = _mapping(raw_spec, f"tables.{table_name}")
        _non_empty_text(spec.get("description"), f"tables.{table_name}.description")
        columns = _mapping(spec.get("columns"), f"tables.{table_name}.columns")
        if not columns:
            raise CatalogError(f"tables.{table_name}.columns không được rỗng")
        for column_name, raw_column in columns.items():
            if not isinstance(column_name, str) or not NAME_PATTERN.fullmatch(column_name):
                raise CatalogError(f"Tên column không hợp lệ: {table_name}.{column_name}")
            column = _mapping(raw_column, f"tables.{table_name}.columns.{column_name}")
            _non_empty_text(column.get("description"), f"tables.{table_name}.columns.{column_name}.description")
            _non_empty_text(column.get("data_type"), f"tables.{table_name}.columns.{column_name}.data_type")
        primary_key = _non_empty_text(spec.get("primary_key"), f"tables.{table_name}.primary_key")
        if primary_key not in columns:
            raise CatalogError(f"Primary key {table_name}.{primary_key} không tồn tại")
        distinct_allowed = spec.get("distinct_allowed", [])
        if not isinstance(distinct_allowed, list) or any(column not in columns for column in distinct_allowed):
            raise CatalogError(f"tables.{table_name}.distinct_allowed chứa column không hợp lệ")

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

