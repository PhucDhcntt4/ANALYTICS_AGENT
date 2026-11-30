"""Các công cụ phân tích được cung cấp cho Agent và MCP Server."""

from __future__ import annotations

from typing import Any

from .bigquery_runtime import (
    BigQuerySQLRejected,
    bigquery_dataset_id,
    bigquery_table_reference,
    check_bigquery_sql,
    describe_bigquery_table,
    execute_bigquery_sql,
    list_bigquery_tables,
)
from .semantic import catalog, metric_spec, table_spec


def list_tables() -> dict[str, Any]:
    """Liệt kê các analytics views đã được phê duyệt."""

    semantic_catalog = catalog()
    discovery = list_bigquery_tables()

    tables = [
        {
            "name": table_name,
            "qualified_name": f"{bigquery_dataset_id()}.{table_name}",
            "description": semantic_catalog["tables"][table_name][
                "description"
            ],
        }
        for table_name in discovery["available"]
    ]

    return {
        "schema": "analytics",
        "dataset": bigquery_dataset_id(),
        "tables": tables,
        "missing_in_runtime": discovery["missing_in_runtime"],
        "not_in_catalog": discovery["not_in_catalog"],
    }


def describe_table(table_name: str) -> dict[str, Any]:
    """Mô tả cột thực tế kết hợp với ý nghĩa nghiệp vụ."""

    return describe_bigquery_table(table_name)


def get_relationships() -> dict[str, Any]:
    """Trả về các quan hệ đã được phê duyệt."""

    relationships = catalog()["relationships"]

    return {
        "relationships": relationships,
        "count": len(relationships),
    }


def get_business_metrics(
    metric_name: str = "",
) -> dict[str, Any]:
    """Đọc công thức và quy tắc của KPI."""

    semantic_catalog = catalog()
    business = semantic_catalog["business"]

    business_context = {
        "currency": business["currency"],
        "timezone": business["timezone"],
        "kpis_verified": business["kpis_verified"],
        "date_interval": business["date_interval"],
        "paid_only_source": business.get("paid_only_source", False),
        "notes": business.get("notes", []),
    }
    for key in (
        "valid_order_states",
        "all_order_states",
        "cancelled_order_states",
    ):
        if key in business:
            business_context[key] = business[key]

    if metric_name:
        return {
            "name": metric_name,
            "metric": metric_spec(metric_name),
            "business": business_context,
        }

    return {
        "metrics": semantic_catalog["metrics"],
        "business": business_context,
    }


def get_distinct_values(
    table_name: str,
    column_name: str,
    limit: int = 20,
) -> dict[str, Any]:
    """Đọc giá trị phân loại trên cột đã được phê duyệt."""

    table = table_spec(table_name)
    allowed_columns = table.get("distinct_allowed", [])

    if column_name not in allowed_columns:
        raise ValueError(
            f"Không được đọc distinct values của "
            f"{table_name}.{column_name}"
        )

    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit phải là số nguyên")

    bounded_limit = min(max(limit, 1), 50)

    # table_name và column_name đã được kiểm tra bằng allowlist
    # trong Semantic Catalog, không lấy trực tiếp từ user.
    sql = f"""
        SELECT
            {column_name} AS value
        FROM {bigquery_table_reference(table_name)}
        WHERE {column_name} IS NOT NULL
        GROUP BY {column_name}
        ORDER BY {column_name}
    """

    result = execute_bigquery_sql(
        sql,
        max_rows=bounded_limit,
    )

    return {
        "table": f"{bigquery_dataset_id()}.{table_name}",
        "column": column_name,
        "values": [
            next(iter(row.values()))
            for row in result["rows"]
            if row
        ],
        "truncated": result["truncated"],
    }


def validate_sql(sql: str) -> dict[str, Any]:
    """Trả kết quả kiểm tra SQL mà không thực thi."""

    try:
        checked_sql, referenced, fingerprint = check_bigquery_sql(sql)
    except BigQuerySQLRejected as exc:
        return {
            "valid": False,
            "error": str(exc),
        }

    return {
        "valid": True,
        "normalized_sql": checked_sql,
        "referenced_views": referenced,
        "sql_hash": fingerprint,
    }


def execute_readonly_sql(
    sql: str,
    parameters: dict[str, Any] | None = None,
    max_rows: int | None = None,
) -> dict[str, Any]:
    """Cổng thực thi SQL duy nhất dành cho Agent."""

    return execute_bigquery_sql(
        sql,
        parameters=parameters,
        max_rows=max_rows,
    )
